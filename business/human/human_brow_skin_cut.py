"""Align upper eyelid polygon edges with the skin shader's UV seam in Workbench."""


def split_lid_seam(tree, geometry, active_uv):
    nodes, link = tree.nodes, tree.links.new
    height = "Human247_LidCover_PositionY"
    threshold = "Human247_LidCover_BrowTopY"

    def make(kind, **settings):
        n = nodes.new(kind)
        for key, setting in settings.items():
            setattr(n, key, setting)
        return n

    def attribute(name, kind="FLOAT"):
        n = make("GeometryNodeInputNamedAttribute", data_type=kind)
        n.inputs["Name"].default_value = name
        return n.outputs["Attribute"]

    def math(operation, first, second):
        n = make("ShaderNodeMath", operation=operation)
        for item, socket in zip((first, second), n.inputs):
            if isinstance(item, (int, float)):
                socket.default_value = item
            else:
                link(item, socket)
        return n.outputs[0]

    def vector(operation, first, second):
        n = make("ShaderNodeVectorMath", operation=operation)
        link(first, n.inputs[0])
        link(second, n.inputs["Scale"] if operation == "SCALE" else n.inputs[1])
        return n.outputs[0]

    def domain(where, value):
        n = make("GeometryNodeFieldOnDomain", domain=where, data_type="FLOAT")
        link(value, n.inputs["Value"])
        return n.outputs[0]

    def capture(geo, fields):
        n = make("GeometryNodeCaptureAttribute", domain="POINT")
        for name, kind, value in fields:
            n.capture_items.new(kind, name)
            link(value, n.inputs[name])
        link(geo, n.inputs["Geometry"])
        return n.outputs

    def neighbor_mean(value, kind):
        n = make("GeometryNodeBlurAttribute", data_type=kind)
        n.inputs["Iterations"].default_value = 1
        link(value, n.inputs["Value"])
        return n.outputs[0]

    delta = math("SUBTRACT", attribute(height), attribute(threshold))
    above = domain("FACE", domain("CORNER", math("GREATER_THAN", delta, 1e-6)))
    below = domain("FACE", domain("CORNER", math("LESS_THAN", delta, -1e-6)))
    crossing = math("MULTIPLY", math("MULTIPLY", above, below), attribute("Human247_LidCover_Upper"))
    quad = math("COMPARE", make("GeometryNodeInputMeshFaceNeighbors").outputs["Vertex Count"], 4)
    patch = make("GeometryNodeSeparateGeometry", domain="FACE")
    link(geometry, patch.inputs["Geometry"])
    link(math("GREATER_THAN", math("MULTIPLY", crossing, quad), .001), patch.inputs["Selection"])
    original = patch.outputs["Selection"]
    split = make("GeometryNodeSplitEdges")
    link(original, split.inputs[0])

    # Each isolated native lid quad splits into four quads once. The new
    # edge midpoints interpolate the two endpoints' moments, so their exact
    # zero crossing is mean(P) - mean(d) * covariance(P, d) / variance(d).
    position = make("GeometryNodeInputPosition").outputs[0]
    signed = domain("POINT", domain("CORNER", delta))
    moments = capture(split.outputs[0], (
        ("d", "FLOAT", signed),
        ("d²", "FLOAT", math("MULTIPLY", signed, signed)),
        ("d·P", "VECTOR", vector("SCALE", position, signed)),
    ))
    subdivide = make("GeometryNodeSubdivideMesh")
    subdivide.inputs["Level"].default_value = 1
    link(moments["Geometry"], subdivide.inputs[0])
    degree = make("GeometryNodeInputMeshVertexNeighbors").outputs["Vertex Count"]
    mean = moments["d"]
    mean_square = math("MULTIPLY", mean, mean)
    variance = math("SUBTRACT", moments["d²"], mean_square)
    crosses = math("GREATER_THAN", variance, math("SUBTRACT", mean_square, 1e-12))
    cut_edge = math("MULTIPLY", math("COMPARE", degree, 3), crosses)
    covariance = vector("SUBTRACT", moments["d·P"], vector("SCALE", position, mean))
    hit = vector("SUBTRACT", position, vector("SCALE", covariance, math("DIVIDE", mean, variance)))

    # A quad center is adjacent to its four edge midpoints. Place it
    # between the two crossed edges to put the texture seam on real edges.
    weight = neighbor_mean(cut_edge, "FLOAT")
    middle = vector("SCALE", neighbor_mean(vector("SCALE", hit, cut_edge), "FLOAT_VECTOR"),
                    math("DIVIDE", 1, weight))
    center = math("MULTIPLY", math("COMPARE", degree, 4), math("GREATER_THAN", weight, .001))
    target = make("GeometryNodeSwitch", input_type="VECTOR")
    link(center, target.inputs["Switch"])
    link(hit, target.inputs["False"])
    link(middle, target.inputs["True"])
    boundary = capture(subdivide.outputs[0], (
        ("Seam", "BOOLEAN", math("MAXIMUM", cut_edge, center)),
        ("Position", "VECTOR", target.outputs[0]),
    ))
    move = make("GeometryNodeSetPosition")
    link(boundary["Geometry"], move.inputs[0])
    link(boundary["Seam"], move.inputs["Selection"])
    link(boundary["Position"], move.inputs["Position"])

    def store(geo, name, kind, field):
        n = make("GeometryNodeStoreNamedAttribute", domain="CORNER", data_type=kind)
        n.inputs["Name"].default_value = name
        link(geo, n.inputs["Geometry"])
        link(boundary["Seam"], n.inputs["Selection"])
        link(field, n.inputs["Value"])
        return n.outputs[0]

    result = store(move.outputs[0], height, "FLOAT", attribute(threshold))
    for name, kind in ((active_uv, "FLOAT2"), ("Human247_LidCover_CurrentUV", "FLOAT_VECTOR"),
                       ("V6_CurrentSkinUV", "FLOAT_VECTOR")):
        sample = make("GeometryNodeSampleNearestSurface", data_type="FLOAT_VECTOR")
        link(original, sample.inputs["Mesh"])
        link(attribute(name, "FLOAT_VECTOR"), sample.inputs["Value"])
        link(position, sample.inputs["Sample Position"])
        result = store(result, name, kind, sample.outputs["Value"])
    join = make("GeometryNodeJoinGeometry")
    link(patch.outputs["Inverted"], join.inputs[0])
    link(result, join.inputs[0])
    # Keep the normal head topology when all lid faces already lie wholly
    # on one side, including the original-skin head with no moving eyelids.
    size = make("GeometryNodeAttributeDomainSize", component="MESH")
    link(original, size.inputs["Geometry"])
    output = make("GeometryNodeSwitch", input_type="GEOMETRY")
    link(size.outputs["Face Count"], output.inputs["Switch"])
    link(geometry, output.inputs["False"])
    link(join.outputs[0], output.inputs["True"])
    return output.outputs[0]
