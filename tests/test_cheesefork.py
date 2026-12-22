import httpx

from technion_mcp.cheesefork import courses, firestore


def test_hex_lesson_type():
    assert courses.hex_lesson_type("הרצאה", "02340124") == "05d405e805e605d005d4"
    assert courses.hex_lesson_type("הרצאה", "03940800") == "sport"
    assert courses.decode_lesson_type("05d405e805e605d005d4") == "הרצאה"


def test_course_file_url():
    assert courses.course_file_url("202601") == "https://sap.cheesefork.cf/courses_2026_200.min.js"
    assert courses.course_file_url("202502") == "https://sap.cheesefork.cf/courses_2025_201.min.js"
    assert courses.course_file_url("202303") == "https://ug.cheesefork.cf/courses_202303.min.js"


def test_parse_course_file():
    assert courses.parse_course_file('var courses_from_rishum = [{"general": {}}];') == [{"general": {}}]


def test_conflicts():
    a = {"course": "1", "type": "t", "group": 10, "day": 0, "start": 600, "end": 720}
    b = {"course": "2", "type": "t", "group": 10, "day": 0, "start": 700, "end": 800}
    c = {"course": "3", "type": "t", "group": 10, "day": 1, "start": 600, "end": 720}
    assert courses.find_conflicts([a, b, c]) == [["1 t 10", "2 t 10"]]


def test_firestore_roundtrip():
    v = {"a": [1, "x", None], "b": {"c": 2}}
    assert firestore.decode(firestore.encode(v)) == v


def test_update_builds_nested_body_and_mask(monkeypatch):
    seen = {}

    def fake_patch(url, params, json, headers, timeout):
        seen.update(params=params, json=json)
        return httpx.Response(200, json={}, request=httpx.Request("PATCH", url))

    monkeypatch.setattr(httpx, "patch", fake_patch)
    tokens = type("T", (), {"id_token": lambda self: "tok"})()
    firestore.SemesterDoc(tokens, "u").update("202601", {("202601_1", "k"): 5}, [("202601_2",)])
    assert seen["json"] == {"fields": {"202601_1": {"mapValue": {"fields": {"k": {"integerValue": "5"}}}}}}
    assert seen["params"] == [("updateMask.fieldPaths", "`202601_1`.`k`"), ("updateMask.fieldPaths", "`202601_2`")]
