from fastapi.testclient import TestClient

import app

client = TestClient(app.app)


def test_page_and_assets_are_served_with_the_right_types():
    assert client.get("/").headers["content-type"].startswith("text/html")
    assert client.get("/styles.css").headers["content-type"].startswith("text/css")
    for script in ("/app.js", "/globe.js"):
        res = client.get(script)
        assert res.status_code == 200
        # Module scripts are refused by browsers unless served as JavaScript
        assert res.headers["content-type"].startswith("text/javascript")


def test_unknown_paths_get_the_page_and_api_paths_404():
    assert "Talent Market Scout" in client.get("/some/deep/link").text
    assert client.get("/api/nope").status_code == 404


def test_files_outside_web_are_never_served():
    for path in ("/app.py", "/..%2fapp.py", "/%2e%2e/app.py", "/..%2f.env"):
        res = client.get(path)
        assert "import" not in res.text[:200]
        assert res.headers["content-type"].startswith("text/html")
