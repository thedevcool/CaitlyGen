"""End-to-end test in mock mode: no API keys, no spend. Needs ffmpeg."""
import json
import os
import subprocess
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parent.parent


@pytest.fixture(scope="module")
def env(tmp_path_factory):
    tmp = tmp_path_factory.mktemp("cg")
    os.environ.update(CG_MOCK="1", CG_DATA_DIR=str(tmp / "data"), CG_NO_WORKER="1", CG_EMAIL_ON_SCRIPT="0")
    sys.path.insert(0, str(ROOT))
    ff = ["ffmpeg", "-y", "-loglevel", "error"]
    subprocess.run([*ff, "-f", "lavfi", "-i", "testsrc2=size=480x854:rate=30", "-f", "lavfi",
                    "-i", "sine=frequency=300", "-t", "4", "-shortest", str(tmp / "me.mp4")], check=True)
    subprocess.run([*ff, "-f", "lavfi", "-i", "smptebars=size=800x800", "-frames:v", "1", str(tmp / "p0.png")], check=True)
    subprocess.run([*ff, "-f", "lavfi", "-i", "mandelbrot=size=600x900", "-frames:v", "1", str(tmp / "p1.jpg")], check=True)
    subprocess.run([*ff, "-f", "lavfi", "-i", "sine=frequency=500", "-t", "2", str(tmp / "note.wav")], check=True)
    from fastapi.testclient import TestClient

    from caitlygen import app as app_module, worker

    return tmp, TestClient(app_module.app), worker


def _run_until(worker, status, db, job_id, limit=5):
    for _ in range(limit):
        worker.tick()
        if db.get_job(job_id)["status"] in (status, "failed"):
            break
    return db.get_job(job_id)


@pytest.mark.parametrize("avatar_name", ["me.mp4", "p1.jpg"])
def test_full_flow(env, avatar_name):
    tmp, client, worker = env
    from caitlygen import db, pipeline  # noqa: F401
    from caitlygen.pipeline import media

    files = [("avatar", (avatar_name, (tmp / avatar_name).read_bytes())),
             ("products", ("p0.png", (tmp / "p0.png").read_bytes())),
             ("products", ("p1.jpg", (tmp / "p1.jpg").read_bytes())),
             ("narration", ("note.wav", (tmp / "note.wav").read_bytes()))]
    r = client.post("/jobs", files=files, data={"brief": "Ad for my shea butter. Handmade.", "target_seconds": "15",
                                                 "captions": "true", "research": "true", "scenes": "true"},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    job_id = r.headers["location"].rsplit("/", 1)[1]

    job = _run_until(worker, "review", db, job_id)
    assert job["status"] == "review", job["error"]
    assert job["mode"] == ("video" if avatar_name.endswith(".mp4") else "photo")
    # Research notes and two AI scene shots were added before the script.
    assert job["data"]["research_notes"] and job["data"]["research_sources"]
    assert len(job["data"]["products"]) == 4
    assert job["data"]["product_labels"][-2:] == ["AI scene shot", "AI scene shot"]
    page = client.get(f"/jobs/{job_id}")
    assert page.status_code == 200 and "What the research found" in page.text
    assert client.get(f"/media/{job_id}/product3").status_code == 200

    # Edit: rewrite a line, then approve.
    segs = job["data"]["script"]["segments"]
    segs[0]["say"] = "Wait, you need to see this."
    r = client.post(f"/jobs/{job_id}/script", data={"script_json": json.dumps({"segments": segs}), "action": "approve"},
                    follow_redirects=False)
    assert r.status_code == 303
    job = _run_until(worker, "done", db, job_id)
    assert job["status"] == "done", job["error"]

    out = Path(job["data"]["output"])
    info = media.probe(out)
    v = next(s for s in info["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (720, 1280)
    assert media.has_audio(out)
    assert job["data"]["seconds"] > 5
    assert client.get(f"/files/{job_id}/final.mp4").status_code == 200
    assert client.get(f"/files/{job_id}/../../caitlygen.sqlite3").status_code == 404


def _wait_images(db, ids, timeout=60):
    import time

    end = time.time() + timeout
    while time.time() < end:
        imgs = [db.get_image(i) for i in ids]
        if all(i["status"] != "pending" for i in imgs):
            return imgs
        time.sleep(0.3)
    raise AssertionError("images still pending")


def test_image_studio(env):
    tmp, client, worker = env
    from caitlygen import db

    # Product photos uploaded with earlier videos are already in the gallery.
    uploads = [i for i in db.list_images() if i["kind"] == "upload"]
    assert uploads, "uploaded product photos should be kept in the gallery"

    before = {i["id"] for i in db.list_images()}
    assert client.post("/images", data={"kind": "presenter", "prompt": "A man in his 30s, denim shirt",
                                         "quality": "fast", "count": "2"}, follow_redirects=False).status_code == 303
    assert client.post("/images", data={"kind": "scene", "prompt": "", "ref_ids": uploads[0]["id"]},
                       follow_redirects=False).status_code == 303
    assert client.post("/images", data={"kind": "clean"}, follow_redirects=False).status_code == 400  # needs a photo
    new = [i["id"] for i in db.list_images() if i["id"] not in before]
    assert len(new) == 3
    made = _wait_images(db, new)
    assert all(i["status"] == "done" for i in made), [i["error"] for i in made]
    presenter = next(i for i in made if i["kind"] == "presenter")
    scene = next(i for i in made if i["kind"] == "scene")
    assert client.get(f"/images/{scene['id']}.jpg").status_code == 200
    page = client.get("/images")
    assert page.status_code == 200 and "Gallery" in page.text
    assert client.get(f"/?me={presenter['id']}&products={scene['id']}").status_code == 200

    # A video made only from gallery images: generated presenter + scene shot.
    r = client.post("/jobs", data={"avatar_image": presenter["id"], "product_images": scene["id"],
                                   "brief": "Quick ad for the shea butter.", "target_seconds": "15"},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    job_id = r.headers["location"].rsplit("/", 1)[1]
    job = _run_until(worker, "review", db, job_id)
    assert job["status"] == "review", job["error"]
    assert job["mode"] == "photo" and job["data"]["product_labels"] == ["from your gallery"]

    # Missing presenter is a friendly error page in the browser.
    r = client.post("/jobs", data={"brief": "x"}, headers={"accept": "text/html"})
    assert r.status_code == 400 and "Add a video or photo of yourself" in r.text


def test_wallet_and_alerts(env, monkeypatch):
    import dataclasses

    from caitlygen import costs, db, notify

    _, client, _ = env
    sent = []
    monkeypatch.setattr(notify, "send", lambda subject, body: sent.append(subject) or True)
    monkeypatch.setattr(costs, "settings", dataclasses.replace(costs.settings, mock=False))

    costs.ensure_wallet()
    costs.ensure_wallet()  # second start must not add the $10 again
    assert db.total_credit() == 10
    start = costs.balance()
    costs.charge("job1", "avatar", 4.0)  # 10 -> ~6: no alert yet
    assert sent == []
    costs.charge("job1", "avatar", 1.5)  # crosses 50%
    assert any("50%" in s for s in sent)
    costs.charge("job1", "avatar", 3.0)  # crosses 25% and 10% in one go: one email
    assert len(sent) == 2
    assert round(costs.balance(), 2) == round(start - 8.5, 2)
    with pytest.raises(costs.BudgetExceeded):
        costs.check(5.0, "Rendering")
    assert any("out of credit" in s for s in sent)

    # Top up and correct the balance from the wallet page.
    assert client.post("/wallet", data={"action": "topup", "usd": "10", "note": "Dec top-up"},
                       follow_redirects=False).status_code == 303
    assert round(costs.balance(), 2) == round(start + 1.5, 2)
    client.post("/wallet", data={"action": "set", "usd": "7.25"})
    assert round(costs.balance(), 2) == 7.25
    page = client.get("/wallet")
    assert page.status_code == 200 and "$7.25" in page.text


def test_budget_guard(env, monkeypatch):
    import dataclasses

    from caitlygen import costs

    live = dataclasses.replace(costs.settings, mock=False)
    monkeypatch.setattr(costs, "settings", live)
    script = {"segments": [{"visual": "avatar", "product_index": 0, "say": "word " * 400}]}
    est = costs.estimate_render(script, "photo")
    assert est["total"] > live.max_job_usd
    with pytest.raises(costs.BudgetExceeded):
        costs.check(est["total"], "test")
    costs.check(0.5, "small job")  # fits in $10
    twin = costs.estimate_render({"segments": [{"visual": "avatar", "product_index": 0, "say": "word " * 78}]}, "video")
    assert twin["total"] < 0.5  # a 30s digital-twin video is well under a dollar
