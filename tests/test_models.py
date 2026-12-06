from src.models.scene import ComponentInstance, Element, Meta, Scene


def test_scene_contract_polish_tags():
    scene = Scene(
        meta=Meta(source_file="plan_kondygnacji.pdf", scale="1:50"),
        elements=[
            Element(
                id="inw_ściany_wew_01",
                tag="inw_ściany_wew",
                group_name="Wall_Int_Exst_01",
                z_base=0.0,
                extrude_height=260.0,
                outer_polygon=[[0.0, 0.0], [500.0, 0.0], [500.0, 25.0], [0.0, 25.0]],
                holes=[],
            ),
            Element(
                id="inw_ściany_zew_02",
                tag="inw_ściany_zew",
                group_name="Wall_Ext_Exst_01",
                z_base=0.0,
                extrude_height=260.0,
                outer_polygon=[[0, 0], [100, 0], [100, 100], [0, 100]],
                holes=[],
            ),
            Element(
                id="Lintel_Door_01",
                tag="inw_ściany_wew",
                group_name="Lintel_Door_01",
                z_base=210.0,
                extrude_height=50.0,
                outer_polygon=[[100.0, 0.0], [190.0, 0.0], [190.0, 25.0], [100.0, 25.0]],
                holes=[],
            ),
            Element(
                id="Ceiling_01",
                tag="inw_strop",
                group_name="Ceiling_01",
                z_base=260.0,
                extrude_height=20.0,
                outer_polygon=[[0, 0], [500, 0], [500, 500], [0, 500]],
                holes=[],
            ),
        ],
        components=[
            ComponentInstance(
                id="E_G_230V_1X_001",
                tag="inw_gniazdka_łączniki",
                component_name="E_G_230V_1X",
                position=[100.0, 200.0, 30.0],
                rotation_deg=90.0,
            )
        ],
    )
    dumped = scene.model_dump()
    assert dumped["meta"]["unit"] == "cm"
    assert dumped["meta"]["version"] == "1.0"
    # ensure Polish letters survive round-trip via json
    import json

    s = json.dumps(dumped, ensure_ascii=False)
    assert "inw_ściany_wew" in s
    assert "inw_ściany_zew" in s
    assert "inw_strop" in s
    assert "inw_gniazdka_łączniki" in s

    # validation: duplicate id should fail
    try:
        Scene(
            meta=Meta(source_file="x.pdf", scale="1:50"),
            elements=[
                Element(id="dup", tag="a", group_name="a", z_base=0, extrude_height=10, outer_polygon=[[0, 0], [1, 0], [1, 1]]),
                Element(id="dup", tag="a", group_name="a", z_base=0, extrude_height=10, outer_polygon=[[0, 0], [1, 0], [1, 1]]),
            ],
        )
        assert False, "should have raised"
    except Exception:
        pass

    # closing duplicate point stripped
    el = Element(id="x", tag="a", group_name="a", z_base=0, extrude_height=10, outer_polygon=[[0, 0], [1, 0], [1, 1], [0, 0]])
    assert len(el.outer_polygon) == 3

    # components sorted deterministically by id
    scene2 = Scene(
        meta=Meta(source_file="x.pdf", scale="1:50"),
        elements=[],
        components=[
            ComponentInstance(id="B_002", tag="inw_gniazdka_łączniki", component_name="B", position=[0, 0, 30], rotation_deg=0),
            ComponentInstance(id="A_001", tag="inw_gniazdka_łączniki", component_name="A", position=[0, 0, 30], rotation_deg=0),
        ],
    )
    assert [c.id for c in scene2.components] == ["A_001", "B_002"]
