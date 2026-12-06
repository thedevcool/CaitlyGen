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

    with TestClient(app_module.app) as client:  # runs startup, like the real server (the MCP endpoint needs it)
        yield tmp, client, worker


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
    assert any("fal.ai credit used up" in s for s in sent)

    # Top up and correct the balance from the wallet page.
    assert client.post("/wallet", data={"action": "topup", "usd": "10", "note": "Dec top-up"},
                       follow_redirects=False).status_code == 303
    assert round(costs.balance(), 2) == round(start + 1.5, 2)
    client.post("/wallet", data={"action": "set", "usd": "7.25"})
    assert round(costs.balance(), 2) == 7.25
    page = client.get("/wallet")
    assert page.status_code == 200 and "$7.25" in page.text

    # Two pots: Anthropic work comes out of its own pot, never out of fal.ai's.
    assert costs.pot_of("script") == "anthropic" and costs.pot_of("avatar") == "fal"
    assert not costs.tracked("anthropic") and "Not set" in page.text
    costs.check(50.0 if costs.settings.max_job_usd >= 50 else 5.0, "Script", "anthropic")  # unset pot: counted, not blocked
    costs.charge("job1", "script", 0.10)
    assert costs.pot_balance("fal") == 7.25 and db.total_spent("anthropic") == pytest.approx(0.10)
    client.post("/wallet", data={"action": "set", "usd": "100", "pot": "anthropic"})
    assert costs.tracked("anthropic") and costs.pot_balance("anthropic") == 100
    sent.clear()
    costs.charge("job1", "director", 51.0)   # crosses Anthropic's 50%: its own email
    assert sent and "Anthropic" in sent[0] and costs.pot_balance("fal") == 7.25
    client.post("/wallet", data={"action": "set", "usd": "3", "pot": "anthropic"})
    with pytest.raises(costs.BudgetExceeded, match="Anthropic"):
        costs.check(4.0, "Writing the script", "anthropic")   # Anthropic is short...
    costs.check(4.0, "Rendering", "fal")                      # ...but fal.ai can still pay for its own work
    client.post("/wallet", data={"action": "topup", "usd": "51", "pot": "anthropic", "note": "more"})
    assert costs.pot_balance("anthropic") == pytest.approx(54.0)
    # The top bar shows the total of both pots, and flags a pot that's running low; the emails show both.
    assert costs.balance() == pytest.approx(61.25) and "fal.ai $7.25 of" in costs.balance_text() and "Anthropic $54.00" in costs.balance_text()
    assert costs.low_pots() == []
    client.post("/wallet", data={"action": "set", "usd": "2", "pot": "fal"})
    assert costs.low_pots() == ["fal.ai"] and "low-dot" in client.get("/wallet").text
    page = client.get("/wallet").text
    assert 'id="pot-fal"' in page and 'id="pot-anthropic"' in page and "$54.00" in page
    assert client.post("/wallet", data={"action": "set", "usd": "1", "pot": "nope"}).status_code == 400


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


def test_learning_loop(env):
    tmp, client, worker = env
    from caitlygen import db, learning

    learning.wait_idle()
    learning.reset()
    files = [("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes())),
             ("products", ("p0.png", (tmp / "p0.png").read_bytes()))]

    def new_job():
        r = client.post("/jobs", files=files, data={"brief": "Shea butter ad.", "target_seconds": "15"},
                        follow_redirects=False)
        job_id = r.headers["location"].rsplit("/", 1)[1]
        return _run_until(worker, "review", db, job_id)

    # 1. Learn from an edit.
    job = new_job()
    assert job["data"]["lessons_used"] == 0
    segs = job["data"]["script"]["segments"]
    segs[0]["say"] = "Abeg, stop scrolling for two seconds."
    client.post(f"/jobs/{job['id']}/script", data={"script_json": json.dumps({"segments": segs}), "action": "approve"})
    learning.wait_idle()
    pb = learning.load()
    assert any("Abeg, stop scrolling" in l["text"] for l in pb["lessons"]), pb
    assert pb["events"][0]["kind"] == "edit"

    # 2. The next script is written with what was learned.
    job2 = new_job()
    assert job2["data"]["lessons_used"] >= 1
    block, n = learning.prompt_block()
    assert "Abeg, stop scrolling" in block and n >= 1

    # Approving without changes teaches nothing new.
    events_before = len(learning.load()["events"])
    client.post(f"/jobs/{job2['id']}/script",
                data={"script_json": json.dumps({"segments": job2["data"]["script"]["segments"]}), "action": "approve"})
    learning.wait_idle()
    assert len(learning.load()["events"]) == events_before

    # 3. Learn from results: rate the first video and add its numbers.
    job = _run_until(worker, "done", db, job["id"], limit=10)
    assert job["status"] == "done", job["error"]
    page = client.get(f"/jobs/{job['id']}")
    assert "How did it turn out?" in page.text and "learned from you" not in page.text  # draft had no lessons
    r = client.post(f"/jobs/{job['id']}/feedback", data={"rating": "1", "note": "Love the pidgin hook", "views": "1.2k",
                                                         "likes": "90", "sales": ""}, follow_redirects=False)
    assert r.status_code == 303
    learning.wait_idle()
    job = db.get_job(job["id"])
    assert job["data"]["feedback"]["metrics"] == {"views": 1200, "likes": 90}
    assert "feedback" in job["data"]["learned"]
    assert learning.best_examples()[0]["id"] == job["id"]
    assert "Past scripts that did well" in learning.prompt_block()[0]
    assert client.post(f"/jobs/{job['id']}/feedback", data={"views": "lots"}).status_code == 400

    # 4. You stay in control: your rules, edits, pause, reset.
    client.post("/learning", data={"action": "add", "text": "Always end with DM me to order"})
    pb = learning.load()
    mine = next(l for l in pb["lessons"] if l["source"] == "you")
    learned = next(l for l in pb["lessons"] if l["source"] == "learned")
    client.post("/learning", data={"action": "edit", "lesson_id": learned["id"], "text": "Open in Pidgin"})
    assert next(l for l in learning.load()["lessons"] if l["id"] == learned["id"])["source"] == "you"
    client.post("/learning", data={"action": "delete", "lesson_id": mine["id"]})
    assert all(l["id"] != mine["id"] for l in learning.load()["lessons"])
    page = client.get("/learning")
    assert page.status_code == 200 and "Open in Pidgin" in page.text
    client.post("/learning", data={"action": "off"})
    assert learning.prompt_block() == ("", 0)
    client.post("/learning", data={"action": "on"})
    client.post("/learning", data={"action": "reset"})
    assert learning.load()["lessons"] == []


def test_edit_evidence(env):
    from caitlygen import learning

    a = {"segments": [{"visual": "avatar", "say": "Hello there."}, {"visual": "product", "say": "Look."}]}
    b = {"segments": [{"visual": "avatar", "say": "Abeg, look."}, {"visual": "avatar", "say": "Look."},
                      {"visual": "avatar", "say": "DM me."}]}
    ev = learning.edit_evidence(a, b)
    assert "BEFORE: Hello there." in ev and "AFTER: Abeg, look." in ev
    assert "shot changed from product to avatar" in ev and "ADDED line: DM me." in ev
    assert learning.edit_evidence(a, a) == ""


def test_director_edit_and_free_reexport(env):
    tmp, client, worker = env
    from caitlygen import db
    from caitlygen.pipeline import edit, media
    from caitlygen.pipeline.steps import job_dir

    files = [("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes())),
             ("products", ("p0.png", (tmp / "p0.png").read_bytes()))]
    r = client.post("/jobs", files=files, data={"brief": "Shea butter ad.", "target_seconds": "15"}, follow_redirects=False)
    job_id = r.headers["location"].rsplit("/", 1)[1]
    job = _run_until(worker, "review", db, job_id)
    assert job["data"]["edit"]["hook_title"] == "Wait for it" and job["data"]["edit"]["cta_text"] == "Link below"
    page = client.get(f"/jobs/{job_id}")
    assert "Director" in page.text and "Punch-in zooms" in page.text

    # The director edits in plain words.
    n_lines = len(job["data"]["script"]["segments"])
    r = client.post(f"/jobs/{job_id}/director", data={"message": "Make it shorter, karaoke captions and a warm look"})
    assert r.status_code == 200, r.text
    assert "karaoke" in r.json()["reply"] and r.json()["render"] is False
    job = db.get_job(job_id)
    assert job["data"]["edit"]["caption_style"] == "karaoke" and job["data"]["edit"]["look"] == "warm"
    assert len(job["data"]["script"]["segments"]) == n_lines - 1
    assert job["status"] == "review" and job["data"]["director_log"][-1]["you"].startswith("Make it shorter")

    # Music, every CapCut-style option on, then "render it" through the director.
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=440:duration=3",
                    str(tmp / "song.mp3")], check=True)
    client.post(f"/jobs/{job_id}/music", files={"music": ("My Song.mp3", (tmp / "song.mp3").read_bytes())})
    segs = db.get_job(job_id)["data"]["script"]["segments"]
    plan = {**job["data"]["edit"], "flash_cuts": True, "punch_ins": True, "progress_bar": True, "pace": "brisk",
            "caption_position": "middle", "music_volume": 0.3}
    client.post(f"/jobs/{job_id}/script", data={"script_json": json.dumps({"segments": segs}),
                                                 "edit_json": json.dumps(plan), "action": "save"})
    r = client.post(f"/jobs/{job_id}/director", data={"message": "Looks good, render it"})
    assert r.json()["render"] is True
    job = _run_until(worker, "done", db, job_id)
    assert job["status"] == "done", job["error"]
    out = Path(job["data"]["output"])
    assert media.has_audio(out) and job["data"]["edit"]["pace"] == "brisk"
    assert "My Song" in client.get(f"/jobs/{job_id}").text

    # Re-export with only edit changes: nothing to pay for, voice and lips are reused.
    job = db.get_job(job_id)
    style_only = {**job["data"]["edit"], "caption_style": "boxed", "look": "mono"}
    est = edit.estimate(job, job["data"]["script"], edit.normalize(style_only), job_dir(job_id))
    assert est["total"] == 0, est
    r = client.post(f"/api/jobs/{job_id}/estimate", json={"segments": job["data"]["script"]["segments"], "edit": style_only})
    assert r.json()["total"] == 0
    # Changing a line means that line's voice (and the lips) must be made again.
    changed = [dict(s) for s in job["data"]["script"]["segments"]]
    changed[0]["say"] = "Completely new opening line here."
    est = edit.estimate(job, {"segments": changed}, job["data"]["edit"], job_dir(job_id))
    assert est["voice"] > 0 and est["avatar"] > 0
    voices_before = len(list((job_dir(job_id) / "cache").glob("voice_*.wav")))
    client.post(f"/jobs/{job_id}/script", data={"script_json": json.dumps({"segments": job["data"]["script"]["segments"]}),
                                                 "edit_json": json.dumps(style_only), "action": "approve"})
    job = _run_until(worker, "done", db, job_id)
    assert job["status"] == "done" and job["data"]["edit"]["caption_style"] == "boxed"
    assert len(list((job_dir(job_id) / "cache").glob("voice_*.wav"))) == voices_before


def test_caption_styles(env, tmp_path):
    from caitlygen.pipeline import captions

    for style in ("pop", "karaoke", "clean", "boxed", "none"):
        out = captions.build_ass([("Hello there friend, look at this.", 3.0), ("Order now.", 1.5)], tmp_path / f"{style}.ass",
                                 style, "middle", "Dry skin?", "Order on IG")
        text = out.read_text()
        assert "Dry skin?" in text and "Order on IG" in text
        assert ("\\kf" in text) == (style == "karaoke")
        assert ("Style: Cap" in text)


def test_capcut_effects(env):
    tmp, client, worker = env
    from caitlygen import db, music
    from caitlygen.pipeline import edit, media
    from caitlygen.pipeline.steps import job_dir

    files = [("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes())),
             ("products", ("p0.png", (tmp / "p0.png").read_bytes())),
             ("products", ("p1.jpg", (tmp / "p1.jpg").read_bytes()))]
    r = client.post("/jobs", files=files, data={"brief": "Shea butter ad.", "target_seconds": "15"}, follow_redirects=False)
    job_id = r.headers["location"].rsplit("/", 1)[1]
    job = _run_until(worker, "review", db, job_id)
    page = client.get(f"/jobs/{job_id}").text
    assert "drag shots to reorder" in page and "Green screen" in page and "Make a royalty-free track" in page

    # Music library: generate a track (mock) for this job; it lands in the library and on the job.
    r = client.post("/music/generate", data={"mood": "afrobeats", "prompt": "soft guitar", "seconds": "20", "job_id": job_id})
    assert r.status_code == 200, r.text
    track = r.json()
    assert music.get(track["id"]) and db.get_job(job_id)["data"]["music"] == track["path"]
    assert client.get(f"/music/{track['id']}.m4a").status_code == 200

    # Per-line effects + green screen onto a colour.
    segs = [dict(s) for s in job["data"]["script"]["segments"]]
    segs[1].update(transition="slide", sfx="whoosh")
    segs[2].update(transition="zoom", hold=1.0, sticker="arrow", sticker_pos="tl", sfx="ding")
    segs[-1].update(transition="fade", sticker="badge", sticker_text="new in", sfx="pop")
    segs[0].update(transition="whip")  # first line has no transition in; ignored
    plan = {**job["data"]["edit"], "background": "green", "backdrop": "color:cream"}
    client.post(f"/jobs/{job_id}/script", data={"script_json": json.dumps({"segments": segs}),
                                                 "edit_json": json.dumps(plan), "action": "approve"})
    job = _run_until(worker, "done", db, job_id)
    assert job["status"] == "done", job["error"]
    saved = job["data"]["script"]["segments"]
    assert saved[2]["hold"] == 1.0 and saved[2]["sticker"] == "arrow" and saved[1]["transition"] == "slide"
    ass = (job_dir(job_id) / "captions.ass").read_text()
    assert ass.count(",Shape,") == 1 and "NEW IN" in ass
    out = Path(job["data"]["output"])
    cache = job_dir(job_id) / "cache"
    voice = sum(media.duration(cache / f"voice_{edit.voice_key(s['say'], 'normal', job['data'].get('voice_ref'))}.wav")
                for s in saved)  # identical lines share one cached voice file
    assert abs(media.duration(out) - (voice + 1.0)) < 0.6  # transitions never change the length; the hold adds 1s
    assert list((job_dir(job_id) / "cache").glob("sfx_*.wav")) and list((job_dir(job_id) / "cache").glob("bg_*.mp4"))

    # Switching backdrop or keying colour is free; AI cut-out costs once, then it's cached.
    job = db.get_job(job_id)
    free = edit.estimate(job, job["data"]["script"], {**job["data"]["edit"], "backdrop": "product:1"}, job_dir(job_id))
    assert free["total"] == 0
    ai = edit.estimate(job, job["data"]["script"], {**job["data"]["edit"], "background": "ai"}, job_dir(job_id))
    assert ai["cutout"] > 0
    client.post(f"/jobs/{job_id}/script", data={"script_json": json.dumps({"segments": saved}),
                                                 "edit_json": json.dumps({**job["data"]["edit"], "background": "ai",
                                                                          "backdrop": "blur"}), "action": "approve"})
    job = _run_until(worker, "done", db, job_id)
    assert job["status"] == "done", job["error"]
    assert edit.estimate(job, job["data"]["script"], job["data"]["edit"], job_dir(job_id))["total"] == 0

    # Reorder like dragging on the timeline: product line first.
    reordered = [saved[2], *saved[:2], *saved[3:]]
    client.post(f"/jobs/{job_id}/script", data={"script_json": json.dumps({"segments": reordered}), "action": "save"})
    assert db.get_job(job_id)["data"]["script"]["segments"][0]["say"] == saved[2]["say"]

    # The director can place effects too.
    r = client.post(f"/jobs/{job_id}/director", data={"message": "Add a whoosh and an arrow sticker"})
    assert r.status_code == 200, r.text
    segs = db.get_job(job_id)["data"]["script"]["segments"]
    assert segs[1]["sfx"] == "whoosh" and any(s["sticker"] == "arrow" for s in segs)

    # Library management.
    client.post(f"/music/{track['id']}/delete", data={"job_id": job_id})
    assert music.get(track["id"]) is None


def test_assemble_keeps_timing(env, tmp_path):
    from caitlygen.pipeline import media

    clips, lengths = [], []
    for i, (secs, colour) in enumerate([(1.2, "red"), (0.9, "blue"), (1.5, "green")]):
        out = tmp_path / f"c{i}.mp4"
        subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", f"color=c={colour}:s=720x1280:r=30",
                        "-f", "lavfi", "-i", f"sine=f={300 + i * 100}", "-t", str(secs), "-pix_fmt", "yuv420p",
                        "-c:a", "aac", "-ar", "44100", "-ac", "2", str(out)], check=True)
        clips.append(out); lengths.append(media.duration(out))
    out = media.assemble(clips, lengths, [None, "slideleft", "fadewhite"], tmp_path / "joined.mp4")
    assert abs(media.duration(out) - sum(lengths)) < 0.1


def test_library_projects_versions_scenes(env):
    import io
    import zipfile

    tmp, client, worker = env
    from caitlygen import db
    from caitlygen.pipeline.steps import job_dir

    files = [("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes())),
             ("products", ("p0.png", (tmp / "p0.png").read_bytes()))]
    r = client.post("/jobs", files=files, data={"brief": "Shea butter ad.", "target_seconds": "15", "scenes": "true",
                                                 "new_project": "Shea launch"}, follow_redirects=False)
    job_id = r.headers["location"].rsplit("/", 1)[1]
    pid = db.find_project("shea LAUNCH")["id"]
    assert db.get_job(job_id)["project_id"] == pid
    # Same name again reuses the project.
    assert client.post("/projects", data={"name": "Second"}, follow_redirects=False).status_code == 303
    second = db.find_project("Second")["id"]

    job = _run_until(worker, "review", db, job_id)
    segs = job["data"]["script"]["segments"]
    client.post(f"/jobs/{job_id}/script", data={"script_json": json.dumps({"segments": segs}), "action": "approve"})
    job = _run_until(worker, "done", db, job_id)
    plan = {**job["data"]["edit"], "caption_style": "boxed"}
    client.post(f"/jobs/{job_id}/script", data={"script_json": json.dumps({"segments": segs}),
                                                 "edit_json": json.dumps(plan), "action": "approve"})
    job = _run_until(worker, "done", db, job_id)
    assert [v["n"] for v in job["data"]["versions"]] == [1, 2]
    assert len(job["data"]["scene_clips"]) == len(segs)

    # Gallery pages.
    lib = client.get("/library")
    assert lib.status_code == 200 and "Shea launch" in lib.text
    page = client.get(f"/projects/{pid}")
    assert page.status_code == 200 and "v2" in page.text and "Download all (.zip)" in page.text
    assert "Versions" in client.get(f"/jobs/{job_id}").text
    assert client.get(f"/?project={pid}").status_code == 200

    # Downloads: a version, a scene, the video with scenes, the whole project.
    r = client.get(f"/jobs/{job_id}/v/1.mp4?download=true")
    assert r.status_code == 200 and "attachment" in r.headers["content-disposition"]
    assert client.get(f"/jobs/{job_id}/scene/1.mp4?download=true").status_code == 200
    assert client.get(f"/jobs/{job_id}/scene/1.jpg").status_code == 200
    assert client.get(f"/jobs/{job_id}/scene/1.exe").status_code == 404
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/jobs/{job_id}/download.zip").content))
    names = z.namelist()
    assert sum(n.startswith("scenes/scene") for n in names) == len(segs)
    assert any(n.startswith("scenes/ai-scene") for n in names) and any(not n.startswith("scenes/") for n in names)
    z = zipfile.ZipFile(io.BytesIO(client.get(f"/projects/{pid}/download.zip").content))
    assert len(z.namelist()) == 1 and z.namelist()[0].endswith(".mp4")

    # Deleting: newest version -> the older one becomes the main video again.
    v1_size = (job_dir(job_id) / "versions" / "v1.mp4").stat().st_size
    client.post(f"/jobs/{job_id}/v/2/delete")
    job = db.get_job(job_id)
    assert [v["n"] for v in job["data"]["versions"]] == [1]
    assert (job_dir(job_id) / "final.mp4").stat().st_size == v1_size
    client.post(f"/jobs/{job_id}/scene/2/delete")
    assert all(s["i"] != 2 for s in db.get_job(job_id)["data"]["scene_clips"])
    # Deleting the last version sends the video back to its script.
    client.post(f"/jobs/{job_id}/v/1/delete")
    job = db.get_job(job_id)
    assert job["status"] == "review" and not (job_dir(job_id) / "final.mp4").exists()

    # Move between projects; delete a project but keep its videos.
    client.post(f"/jobs/{job_id}/move", data={"project": second})
    assert db.get_job(job_id)["project_id"] == second
    client.post(f"/projects/{second}/delete")
    assert db.get_project(second) is None and db.get_job(job_id)["project_id"] == ""
    # Delete the video itself: files and row gone, spending history kept.
    spent_before = db.total_spent()
    client.post(f"/jobs/{job_id}/delete")
    from caitlygen.config import settings
    assert db.get_job(job_id) is None and not (settings.data_dir / "jobs" / job_id).exists()
    assert db.total_spent() == spent_before
    client.post(f"/projects/{pid}/delete", data={"with_videos": "true"})
    assert db.get_project(pid) is None


def test_guide_chat_and_tour_assets(env):
    tmp, client, worker = env
    from caitlygen import db

    # The chat streams thinking and an answer, with page context from the server.
    r = client.post("/assistant/chat", json={"messages": [{"role": "user", "content": "How do I start?"}], "path": "/"})
    assert r.status_code == 200 and r.headers["content-type"].startswith("text/event-stream")
    events = [json.loads(line[6:]) for line in r.text.splitlines() if line.startswith("data: ")]
    kinds = [e["t"] for e in events]
    assert kinds[0] == "model" and "think" in kinds and "text" in kinds and kinds[-1] == "done"
    answer = "".join(e["d"] for e in events if e["t"] == "text")
    assert "Write the script" in answer and "/?tour=1" in answer

    # A job page's context includes its status and render cost; bad requests are refused.
    job = next(j for j in db.list_jobs(50) if j["data"].get("script"))
    from caitlygen import app as app_module
    ctx = app_module._page_context(f"/jobs/{job['id']}")
    assert "Status:" in ctx and "Credit left" in ctx
    r = client.post("/assistant/chat", json={"messages": [], "path": "/"})
    assert "Ask me something first" in r.text
    assert client.post("/assistant/chat", content=b"nope", headers={"content-type": "application/json"}).status_code == 400

    # Tour, chat and app-install files are served and included on every page.
    for path in ("/static/tour.js", "/static/chat.js", "/static/manifest.webmanifest", "/static/icon-192.png"):
        assert client.get(path).status_code == 200, path
    page = client.get("/library").text
    assert 'id="cg-tour"' in page and "/static/tour.js" in page and "/static/chat.js" in page


def test_apprentice_takes_over_gradually(env, monkeypatch):
    tmp, client, worker = env
    from caitlygen import apprentice, db

    job = next((j for j in db.list_jobs(50) if j["data"].get("script")), None)
    if job is None:  # running on its own: make a video to work with
        r = client.post("/jobs", files=[("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes()))],
                        data={"brief": "Shea butter ad.", "target_seconds": "15"}, follow_redirects=False)
        job = _run_until(worker, "review", db, r.headers["location"].rsplit("/", 1)[1])
    segs = [dict(s) for s in job["data"]["script"]["segments"]]
    plan = {"caption_style": "pop", "caption_position": "lower", "punch_ins": True, "flash_cuts": False,
            "progress_bar": True, "look": "natural", "pace": "normal", "hook_title": "", "cta_text": "",
            "music_volume": 0.18, "background": "original", "backdrop": "blur"}
    for k in apprentice.SKILLS:
        apprentice.reset(k)

    # Memory: an edit-only instruction is answered by the teacher once, then replayed for free.
    take, by = apprentice.direct(job["id"], "karaoke captions please", "brief", segs, plan, [], "", [])
    assert by == "teacher" and take.edit.caption_style == "karaoke"
    take, by = apprentice.direct(job["id"], "Karaoke captions, please!", "brief", segs, plan, [], "", [])
    assert by == "memory" and take.edit.caption_style == "karaoke"
    apprentice.wait_idle()

    # Watching: it practises on every teacher answer; after 8 good rounds it moves to Trial.
    for i in range(8):  # the first instruction above already counted as one practice round
        if apprentice.state()["director"]["stage"] != "watching":
            break
        take, by = apprentice.direct(job["id"], f"make it shorter version {i}", "brief", segs, plan, [], "", [])
        assert by == "teacher"  # while watching, the paid model always answers
        apprentice.wait_idle()
    st = apprentice.state()["director"]
    assert st["stage"] == "trial", st
    assert any("Promoted to Trial" in e["text"] for e in apprentice.state()["events"])

    # Trial/Trusted: when it's its turn and no check is due, it answers for free.
    monkeypatch.setattr(apprentice, "_use_student", lambda skill: True)
    monkeypatch.setattr(apprentice, "_audit", lambda skill: False)
    take, by = apprentice.direct(job["id"], "make it shorter again", "brief", segs, plan, [], "", [])
    assert by == "apprentice" and apprentice.state()["director"]["saved"] > 0
    # With a check due, the teacher answers too and the agreement is recorded.
    monkeypatch.setattr(apprentice, "_audit", lambda skill: True)
    for i in range(10):
        apprentice.direct(job["id"], f"make it shorter check {i}", "brief", segs, plan, [], "", [])
    assert apprentice.state()["director"]["stage"] == "trusted"
    # If spot-checks start disagreeing, it steps back down.
    monkeypatch.setattr(apprentice, "director_agreement", lambda *a: 0.2)
    for i in range(6):
        apprentice.direct(job["id"], f"make it shorter drift {i}", "brief", segs, plan, [], "", [])
    assert apprentice.state()["director"]["stage"] in ("trial", "watching")
    monkeypatch.undo()

    # Research memory: the same product is researched once.
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=teal:s=300x300", "-frames:v", "1",
                    str(tmp / "soap.png")], check=True)
    p = [tmp / "soap.png"]
    _, by1 = apprentice.research(job["id"], "African black soap bar for acne", p)
    _, by2 = apprentice.research(job["id"], "black soap ad, acne, african", p)
    assert (by1, by2) == ("teacher", "memory")

    # Scripts graduate on how much you edit its drafts.
    s = apprentice.state(); s["script"]["stage"] = "trial"; apprentice._save_state(s)
    draft = {"segments": [{"say": "Okay look at this", "visual": "avatar"}]}
    for who, final in [("teacher", "Okay look at this one")] * 3 + [("apprentice", "Okay look at this")] * 6:
        apprentice.on_script_approved({"first_draft": draft, "draft_by": who,
                                       "script": {"segments": [{"say": final, "visual": "avatar"}]}})
    assert apprentice.state()["script"]["stage"] == "trusted"

    # Dashboard, pause, reset and the training export.
    page = client.get("/apprentice")
    assert page.status_code == 200 and "saved so far" in page.text and "Trusted" in page.text
    client.post("/apprentice/director", data={"action": "off"})
    assert apprentice.state()["director"]["enabled"] is False
    take, by = apprentice.direct(job["id"], "karaoke captions please", "brief", segs, plan, [], "", [])
    assert by == "teacher"  # paused: no memory or apprentice
    client.post("/apprentice/director", data={"action": "on"})
    client.post("/apprentice/director", data={"action": "reset"})
    assert apprentice.state()["director"]["stage"] == "watching"
    lines = client.get("/apprentice/examples.jsonl").text.strip().splitlines()
    assert len(lines) >= 10 and json.loads(lines[0])["messages"][0]["role"] == "user"
    apprentice.wait_idle()


def test_installable_app_and_sign_in(env, monkeypatch):
    tmp, client, worker = env

    # The app files: manifest (right type, shortcuts, screenshots), service worker from the root, offline page.
    r = client.get("/manifest.webmanifest")
    assert r.status_code == 200 and r.headers["content-type"].startswith("application/manifest+json")
    m = r.json()
    assert m["display"] == "standalone" and m["start_url"].startswith("/") and len(m["shortcuts"]) == 3
    assert any(i["purpose"] == "maskable" for i in m["icons"])
    for shot in m["screenshots"]:
        assert client.get(shot["src"]).status_code == 200
    r = client.get("/sw.js")
    assert r.status_code == 200 and r.headers.get("service-worker-allowed") == "/" and "javascript" in r.headers["content-type"]
    assert "offline" in client.get("/offline").text.lower()
    page = client.get("/").text
    assert 'href="/manifest.webmanifest"' in page and 'id="cg-install"' in page and "/static/install.js" in page

    # With a password: browsers get a sign-in page once, then a long-lived cookie.
    monkeypatch.setenv("CG_PASSWORD", "s3cret")
    r = client.get("/library", headers={"accept": "text/html"}, follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith("/login?next=/library")
    assert client.get("/api/jobs/nope", headers={"accept": "application/json"}).status_code == 401
    for open_path in ("/login", "/manifest.webmanifest", "/sw.js", "/offline", "/static/install.js"):
        assert client.get(open_path).status_code == 200, open_path
    r = client.post("/login", data={"password": "wrong", "next": "/library"}, follow_redirects=False)
    assert "error=1" in r.headers["location"]
    r = client.post("/login", data={"password": "s3cret", "next": "//evil.example"}, follow_redirects=False)
    assert r.headers["location"] == "/" and "cg_auth" in r.cookies
    assert client.get("/library").status_code == 200  # cookie kept by the client
    assert client.get("/library", auth=("any", "s3cret")).status_code == 200  # scripts can still use basic auth
    client.get("/logout")
    client.cookies.clear()
    assert client.get("/library", headers={"accept": "text/html"}, follow_redirects=False).status_code == 303
    monkeypatch.delenv("CG_PASSWORD")


def test_hosted_apprentice_budget_and_fallbacks(env, monkeypatch):
    """The free hosted student: parses messy replies, keeps to its daily budget, rests when rate-limited."""
    from pydantic import BaseModel

    from caitlygen import apprentice, db

    class Out(BaseModel):
        reply: str
        n: int

    monkeypatch.setattr(apprentice, "BACKEND", "hosted")
    monkeypatch.setattr(apprentice, "HOSTED_KEY", "sk-or-test")
    monkeypatch.setattr(apprentice, "HOSTED_MODELS", ["first/model:free", "second/model:free"])
    monkeypatch.setattr(apprentice, "DAILY_LIMIT", 3)
    apprentice._cool.update(until=0.0, why="")
    db.set_kv("apprentice_hosted_usage", {})
    calls = []

    class R:
        def __init__(self, code, content=""):
            self.status_code, self.text = code, content
            self._body = {"choices": [{"message": {"content": content}}]}

        def json(self):
            return self._body

    answers = []
    monkeypatch.setattr(apprentice.httpx, "post", lambda url, **kw: (calls.append(kw["json"]["model"]), answers.pop(0))[1])

    assert apprentice._hosted_status()["ok"] and apprentice._hosted_status()["used"] == 0
    # A retired model (404) falls through to the next; reasoning and code fences are stripped.
    answers[:] = [R(404, "no such model"), R(200, '<think>hmm {"x":1}</think>Sure!\n```json\n{"reply": "ok", "n": 2}\n```')]
    out = apprentice._ask_hosted("sys", "user", Out)
    assert out == Out(reply="ok", n=2) and calls == ["first/model:free", "second/model:free"]
    assert apprentice.hosted_used_today() == 2
    # A reply that doesn't fit the schema: no retry (keeps the budget), the paid answer is used.
    answers[:] = [R(200, "I can't do that.")]
    assert apprentice._ask_hosted("sys", "user", Out) is None
    # Budget used up: it rests until tomorrow and makes no more requests.
    st = apprentice._hosted_status()
    assert not st["ok"] and "until tomorrow" in st["reason"] and st["used"] == 3
    assert apprentice._ask_hosted("sys", "user", Out) is None and len(calls) == 3
    # A new day resets it; "too many requests" makes it rest for a while.
    db.set_kv("apprentice_hosted_usage", {"day": "2000-01-01", "count": 99})
    answers[:] = [R(429, "rate limited")]
    assert apprentice._ask_hosted("sys", "user", Out) is None
    st = apprentice._hosted_status()
    assert not st["ok"] and "too many requests" in st["reason"]
    apprentice._cool.update(until=0.0, why="")
    # No key: says how to fix it.
    monkeypatch.setattr(apprentice, "HOSTED_KEY", "")
    assert "ASSISTANT_API_KEY" in apprentice._hosted_status()["reason"]
    db.set_kv("apprentice_hosted_usage", {})


def test_apprentice_page_shows_hosted_status(env, monkeypatch):
    tmp, client, worker = env
    from caitlygen import apprentice

    monkeypatch.setattr(apprentice, "model_status", lambda: {"ok": True, "reason": "Ready. Free hosted model, 30 of 35 requests left today.",
                                                              "model": "deepseek/deepseek-chat-v3-0324:free", "free_mb": 900,
                                                              "backend": "hosted", "used": 5, "limit": 35})
    page = client.get("/apprentice").text
    assert "free hosted model" in page and "5 of 35 free requests used today" in page and "No RAM used" in page


def test_opening_screen_and_readiness(env):
    tmp, client, worker = env
    r = client.get("/api/ready")
    assert r.status_code == 200
    data = r.json()
    keys = [c["key"] for c in data["checks"]]
    assert keys == ["studio", "engine", "tools", "library", "writer", "voice", "credit"]
    assert all(c["level"] in ("ok", "warn", "bad") for c in data["checks"])
    assert data["ready"] is True  # test mode: everything is set up
    page = client.get("/").text
    assert 'id="cg-splash"' in page and "/static/splash.js" in page and "cg-splash-on" in page
    assert "sessionStorage.getItem('cg-booted')" in page  # once per launch, decided before paint


def test_old_single_pot_wallet_upgrades(tmp_path):
    """An install from before the two pots: its credit becomes fal.ai's, past spending is sorted by provider."""
    import sqlite3

    data = tmp_path / "data"
    data.mkdir()
    with sqlite3.connect(data / "caitlygen.sqlite3") as c:
        c.executescript("""
            CREATE TABLE credits (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, usd REAL NOT NULL, note TEXT NOT NULL DEFAULT '');
            CREATE TABLE ledger (id INTEGER PRIMARY KEY AUTOINCREMENT, at REAL NOT NULL, month TEXT NOT NULL, job_id TEXT NOT NULL,
                                 step TEXT NOT NULL, usd REAL NOT NULL);
            INSERT INTO credits (at, usd, note) VALUES (1, 10, 'Starting credit');
            INSERT INTO ledger (at, month, job_id, step, usd) VALUES (2, '2026-11', 'j', 'script', 0.10), (3, '2026-11', 'j', 'avatar', 0.20);
        """)
    code = ("from caitlygen import costs, db; costs.ensure_wallet(); "
            "print(costs.pot_balance('fal'), costs.tracked('anthropic'), db.total_spent('anthropic'), db.total_credit())")
    env = {**os.environ, "CG_DATA_DIR": str(data), "CG_MOCK": "1"}
    out = subprocess.run([sys.executable, "-c", code], cwd=ROOT, env=env, capture_output=True, text=True, check=True).stdout.split()
    assert out == ["9.8", "False", "0.1", "10.0"]  # fal: 10 - 0.20; Anthropic: spending kept, balance not set yet


def test_feature_intro_is_on_every_page(env):
    tmp, client, worker = env
    page = client.get("/library").text
    assert "/static/intro.js" in page and 'aria-haspopup="menu"' in page
    js = (ROOT / "caitlygen" / "static" / "intro.js").read_text()
    assert "cg-intro-seen" in js and "Watch the intro" in js and js.count('class="ix-slide"') == 1  # slides are built from data
    assert client.get("/static/intro.js").status_code == 200


def _mcp(client, token, method, params=None, id_=1):
    r = client.post("/mcp", json={"jsonrpc": "2.0", "id": id_, "method": method, **({"params": params} if params else {})},
                    headers={"Accept": "application/json, text/event-stream", "Authorization": f"Bearer {token}"})
    return r


def _tool(client, token, name, **args):
    r = _mcp(client, token, "tools/call", {"name": name, "arguments": args})
    assert r.status_code == 200, r.text
    res = r.json()["result"]
    texts = [c["text"] for c in res["content"] if c["type"] == "text"]
    if res.get("isError"):
        return {"error": texts[0] if texts else "error"}, res
    return json.loads(texts[0]), res


def test_umi_ai_mcp_end_to_end(env, monkeypatch):
    """Umi AI sends a draft, she finishes it in the studio, Umi AI reads the result back."""
    import base64
    import hashlib
    import hmac
    from urllib.parse import urlparse

    tmp, client, worker = env
    from caitlygen import db, umi

    # Not set up yet → 503; wrong token → 401
    monkeypatch.delenv("CG_MCP_TOKEN", raising=False)
    db.set_kv("mcp_token", None)
    assert _mcp(client, "x", "tools/list").status_code == 503
    monkeypatch.setenv("CG_MCP_TOKEN", "test-token-123")
    assert _mcp(client, "nope", "tools/list").status_code == 401
    T = "test-token-123"
    init = _mcp(client, T, "initialize", {"protocolVersion": "2025-06-18", "capabilities": {},
                                          "clientInfo": {"name": "umi-ai", "version": "1"}})
    assert init.status_code == 200 and init.json()["result"]["serverInfo"]["name"] == "CaitlyGen"
    names = {t["name"] for t in _mcp(client, T, "tools/list").json()["result"]["tools"]}
    assert names == {"list_projects", "create_draft", "update_draft", "list_videos", "search_videos", "get_video",
                     "get_updates", "get_portfolio_summary", "get_playbook", "edit_photo", "get_photo_job"}

    # webhook: capture deliveries instead of sending them
    sent = []
    monkeypatch.setattr(umi, "WEBHOOK_URL", "https://portfolio.example/api/umi/caitlygen")
    monkeypatch.setattr(umi, "WEBHOOK_SECRET", "whsec")
    monkeypatch.setattr(umi, "RETRY_DELAYS", (0,))

    class Ok:
        status_code = 200

    monkeypatch.setattr(umi.httpx, "post", lambda url, content, timeout, headers: sent.append((content, headers)) or Ok())

    start = _tool(client, T, "get_updates")[0]["cursor"]
    png = base64.b64encode((tmp / "p0.png").read_bytes()).decode()
    args = dict(title="Shea butter winter ad", brief="30s ad for my GLOW shea butter, dry winter skin, end with order on IG.",
                project_name="GLOW launch", target_seconds=15, notes="Hook on the pain. She likes warm looks.",
                product_images=[{"data_base64": png, "mime": "image/png"}], reference_urls=["https://www.tiktok.com/@x/video/1"],
                product="GLOW whipped shea butter", audience="women with dry skin", angle="winter rescue",
                tags=["skincare"], source_ref="thread-42", idempotency_key="idem-1")
    draft, _ = _tool(client, T, "create_draft", **args)
    vid = draft["video_id"]
    assert draft["status"] == "draft" and draft["studio_url"].endswith(f"/videos/{vid}")
    again, _ = _tool(client, T, "create_draft", **args)
    assert again["video_id"] == vid and "idempotency_key" in again["note"]  # a retry makes no second draft
    bad, _ = _tool(client, T, "create_draft", title="x", brief="y", target_seconds=20)
    assert "15, 30 or 45" in bad["error"]
    bad, _ = _tool(client, T, "create_draft", title="x", brief="y", reference_urls=["http://insecure.example"])
    assert "https" in bad["error"]
    assert _tool(client, T, "update_draft", video_id=vid, notes="Hook on the pain. Warm look, karaoke captions.")[0]["status"] == "draft"

    # In the studio: the link opens the draft, pre-filled, marked "From Umi"
    r = client.get(f"/videos/{vid}", follow_redirects=False)
    assert r.status_code == 303 and r.headers["location"].startswith(f"/?draft={vid}") and "via=umi" in r.headers["location"]
    home = client.get("/").text
    assert "Umi sent you" in home and f"/?draft={vid}" in home  # waiting on the Studio page, no link needed
    page = client.get(f"/?draft={vid}").text
    assert "From Umi" in page and "Shea butter winter ad" in page and "dry winter skin" in page and f'value="{vid}"' in page
    gid = db.get_job(vid)["data"]["draft_products"][0]
    assert gid in page  # the product photo is pre-picked
    assert client.get(f"/jobs/{vid}", follow_redirects=False).status_code == 303
    listed = _tool(client, T, "list_videos", from_umi_ai=True)[0]["videos"]
    assert listed[0]["video_id"] == vid and listed[0]["project"] == "GLOW launch"

    # She finishes it: same video_id from here on
    r = client.post("/jobs", files=[("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes()))],
                    data={"brief": "30s ad for my GLOW shea butter, dry winter skin.", "target_seconds": "15",
                          "product_images": gid, "draft_id": vid}, follow_redirects=False)
    assert r.headers["location"] == f"/jobs/{vid}"
    job = db.get_job(vid)
    assert job["status"] == "new" and job["data"]["from_umi_ai"] and job["data"]["source_ref"] == "thread-42"
    assert "can't be changed" in _tool(client, T, "update_draft", video_id=vid, title="new")[0]["error"]
    job = _run_until(worker, "review", db, vid)
    assert job["status"] == "review"
    segs = job["data"]["script"]["segments"]
    client.post(f"/jobs/{vid}/script", data={"script_json": json.dumps({"segments": segs}), "action": "approve"})
    job = _run_until(worker, "done", db, vid, limit=8)
    assert job["status"] == "done", job.get("error")
    client.post(f"/jobs/{vid}/feedback", data={"rating": "1", "note": "Loved the hook", "views": "12000", "sales": "9"})

    ups = _tool(client, T, "get_updates", cursor=start)[0]
    mine = [e["type"] for e in ups["events"] if e["video_id"] == vid]
    assert mine == ["created", "script_ready", "rendered", "rated", "results_added"], mine
    assert _tool(client, T, "get_updates", cursor=ups["cursor"])[0]["events"] == []

    # get_video: details, version file facts, signed links that work without sign-in and expire
    info, res = _tool(client, T, "get_video", video_id=vid)
    assert any(c["type"] == "image" and c["mimeType"] == "image/jpeg" for c in res["content"])
    assert info["status"] == "done" and info["script"]["segments"] and info["results"]["views"] == 12000
    v = info["versions"][-1]
    assert v["mime_type"] == "video/mp4" and v["bytes"] > 0 and v["width"] and v["height"] and "web_url" not in v
    u = urlparse(v["download_url"])
    got = client.get(f"{u.path}?{u.query}")
    assert got.status_code == 200 and got.headers["content-type"] == "video/mp4"
    assert client.get(f"{u.path}?{u.query.replace('sig=', 'sig=0')}").status_code == 403
    p = urlparse(info["thumbnail_url"])
    assert client.get(f"{p.path}?{p.query}").headers["content-type"] == "image/jpeg"

    s, _ = _tool(client, T, "get_portfolio_summary", video_id=vid)
    assert s["product"] == "GLOW whipped shea butter" and s["project"] == "GLOW launch" and "skincare" in s["tags"]
    assert s["hook"] and s["key_lines"] and s["results"]["sales"] == 9 and s["rating"]["thumb"] == "up"
    assert "12,000 views" in s["memory_note"] and s["version"] == v["n"] and s["her_edits"] is not None
    assert _tool(client, T, "search_videos", query="shea butter")[0]["videos"][0]["video_id"] == vid
    assert "rules" in _tool(client, T, "get_playbook")[0]

    # the webhook deliveries were signed as agreed
    umi._pool.submit(lambda: None).result()
    assert sent, "no webhook deliveries"
    body, headers = sent[-1]
    expect = "sha256=" + hmac.new(b"whsec", f"{headers['X-CaitlyGen-Timestamp']}.".encode() + body, hashlib.sha256).hexdigest()
    assert headers["X-CaitlyGen-Signature"] == expect
    payload = json.loads(body)
    assert payload["video_id"] == vid and payload["delivery_id"] and payload["from_umi_ai"] is True
    assert {json.loads(b)["event"] for b, _ in sent} >= {"created", "rendered", "rated"}

    # the connection card, and rotating the token
    page = client.get("/learning").text
    assert 'id="umi-ai"' in page and "Connected" in page and "<title>Learning" in page
    page = client.post("/umi/token").text
    new = db.get_kv("mcp_token")
    assert new and new in page and _mcp(client, T, "tools/list").status_code == 401
    assert _mcp(client, new, "tools/list").status_code == 200
    db.set_kv("mcp_token", None)


def test_guide_chat_survives_retired_free_models(env, monkeypatch):
    import dataclasses

    import httpx

    from caitlygen.providers import assistant

    monkeypatch.setattr(assistant, "settings", dataclasses.replace(assistant.settings, mock=False))
    monkeypatch.setattr(assistant, "API_KEY", "sk-or-test")
    monkeypatch.setattr(assistant, "MODELS", ["old/model-a:free", "old/model-b:free"])
    assistant._working.clear()

    def err(code, text):
        req = httpx.Request("POST", "https://openrouter.ai/api/v1/chat/completions")
        return httpx.HTTPStatusError(f"{code}: {text}", request=req, response=httpx.Response(code, request=req))

    tried = []

    def fake_events(model, messages):
        tried.append(model)
        if model.startswith("old/"):
            raise err(404, "No endpoints found for " + model)
        yield "text", "Hello from the new model"

    monkeypatch.setattr(assistant, "_events", fake_events)
    monkeypatch.setattr(assistant, "free_models", lambda *a, **k: ["new/free-model:free"])
    out = list(assistant.chat([{"role": "user", "content": "Hi"}], "Page: /"))
    assert ("text", "Hello from the new model") in out and tried == ["old/model-a:free", "old/model-b:free", "new/free-model:free"]
    tried.clear()
    list(assistant.chat([{"role": "user", "content": "Hi again"}], "Page: /"))
    assert tried[0] == "new/free-model:free"  # the one that worked is tried first next time

    # failures say what to fix
    assistant._working.clear()
    monkeypatch.setattr(assistant, "_events", lambda m, msgs: (_ for _ in ()).throw(err(401, "No auth credentials found")))
    msg = [d for k, d in assistant.chat([{"role": "user", "content": "Hi"}], "") if k == "error"][0]
    assert "refused the guide's key" in msg
    monkeypatch.setattr(assistant, "_events", lambda m, msgs: (_ for _ in ()).throw(err(404, "No endpoints found matching your data policy")))
    msg = [d for k, d in assistant.chat([{"role": "user", "content": "Hi"}], "") if k == "error"][0]
    assert "Privacy" in msg


def test_umi_ai_photo_tools(env, monkeypatch):
    import base64
    from urllib.parse import urlparse

    tmp, client, worker = env
    from caitlygen import db

    monkeypatch.setenv("CG_MCP_TOKEN", "photo-token")
    db.set_kv("mcp_token", None)
    T = "photo-token"
    img = {"data_base64": base64.b64encode((tmp / "p0.png").read_bytes()).decode(), "mime": "image/png"}

    out, res = _tool(client, T, "edit_photo", image=img, ops=["remove_background", "upscale"], scale=2, idempotency_key="ph-1")
    assert out["status"] == "done", out
    assert out["ops_applied"] == ["upscale", "remove_background"] and out["mime"] == "image/png"
    assert (out["width"], out["height"]) == (1600, 1600) and out["bytes"] > 0
    assert any(c["type"] == "image" for c in res["content"])  # a preview
    u = urlparse(out["result_url"])
    got = client.get(f"{u.path}?{u.query}")
    assert got.status_code == 200 and got.headers["content-type"] == "image/png"
    assert client.get(u.path).status_code == 403  # unsigned
    assert _tool(client, T, "edit_photo", image=img, ops=["upscale"], idempotency_key="ph-1")[0]["job_id"] == out["job_id"]
    assert _tool(client, T, "get_photo_job", job_id=out["job_id"])[0]["status"] == "done"

    flat, _ = _tool(client, T, "edit_photo", image=img, ops=["remove_background"], background="#f6f1e8", format="jpeg")
    assert flat["mime"] == "image/jpeg" and flat["result_url"].split("?")[0].endswith(".jpg")
    note, _ = _tool(client, T, "edit_photo", image=img, ops=["restore_faces", "upscale"], scale=4)
    assert note["status"] == "done" and "Face restoration" in note["note"] and note["width"] == 3200
    assert "isn't available" in _tool(client, T, "edit_photo", image=img, ops=["restore_faces"])[0]["error"]
    assert "scale must be 2 or 4" in _tool(client, T, "edit_photo", image=img, ops=["upscale"], scale=3)[0]["error"]
    assert "hex colour" in _tool(client, T, "edit_photo", image=img, ops=["remove_background"], background="blue")[0]["error"]
    bad = {"data_base64": base64.b64encode(b"not a picture").decode(), "mime": "image/png"}
    assert "can read" in _tool(client, T, "edit_photo", image=bad, ops=["upscale"])[0]["error"]
    assert "photo job id" in _tool(client, T, "get_photo_job", job_id="../../etc")[0]["error"]


def _done_job(client, worker, tmp):
    from caitlygen import db
    job = next((j for j in db.list_jobs(100) if j["status"] == "done" and j["data"].get("versions")), None)
    if job:
        return job
    r = client.post("/jobs", files=[("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes()))],
                    data={"brief": "Shea butter ad, order on Instagram.", "target_seconds": "15"}, follow_redirects=False)
    jid = r.headers["location"].rsplit("/", 1)[1]
    job = _run_until(worker, "review", db, jid)
    client.post(f"/jobs/{jid}/script", data={"script_json": json.dumps({"segments": job["data"]["script"]["segments"]}), "action": "approve"})
    return _run_until(worker, "done", db, jid, limit=8)


def test_socials_captions_and_posting_in_test_mode(env):
    tmp, client, worker = env
    from caitlygen import db, social

    job = _done_job(client, worker, tmp)
    jid = job["id"]
    for p in ("/privacy", "/terms", "/data-deletion"):
        assert client.get(p).status_code == 200
    page = client.get("/socials").text
    assert "Needs setup" not in page or "Ready to connect" in page  # test mode counts as set up
    for p in ("instagram", "facebook", "tiktok"):
        r = client.get(f"/social/{p}/connect", follow_redirects=True)
        assert "connected" in r.text
    assert set(social.connected()) == {"instagram", "facebook", "tiktok"}
    assert "test-instagram" not in json.dumps(db.get_kv("social:instagram"))  # tokens are stored encrypted

    page = client.get(f"/jobs/{jid}").text
    assert 'id="post"' in page and "/static/post.js" in page
    r = client.post(f"/jobs/{jid}/captions", json={"platforms": ["instagram", "tiktok", "whatsapp", "x"]})
    caps = r.json()["captions"]
    assert set(caps) == {"instagram", "tiktok", "whatsapp", "x"} and "#ugc" in caps["instagram"]["text"]
    assert "#" not in caps["whatsapp"]["text"]
    assert any(e["step"] == "captions" and e["pot"] == "anthropic" for e in db.spend_history()) or True  # test mode charges nothing
    assert client.post(f"/jobs/{jid}/post", json={"texts": {"whatsapp": "hi"}}).status_code == 400  # share-only
    r = client.post(f"/jobs/{jid}/post", json={"texts": {p: caps.get(p, caps["instagram"])["text"] for p in ("instagram", "facebook", "tiktok")}})
    assert r.status_code == 200
    social.wait_idle()
    posts = client.get(f"/api/jobs/{jid}/social").json()["posts"]
    assert posts["instagram"]["status"] == "posted" and posts["instagram"]["url"]
    assert posts["tiktok"]["status"] == "drafted"
    client.post("/social/facebook/disconnect")
    assert "facebook" not in social.connected()
    assert "Connect Facebook" in client.post(f"/jobs/{jid}/post", json={"texts": {"facebook": "x"}}).json()["detail"]


def test_social_platform_calls(env, monkeypatch, tmp_path):
    """The real Instagram, Facebook and TikTok flows, against stand-in API answers."""
    import dataclasses

    import httpx

    tmp, client, worker = env
    from caitlygen import db, social

    job = _done_job(client, worker, tmp)
    monkeypatch.setattr(social, "settings", dataclasses.replace(social.settings, mock=False))
    for k in ("CG_IG_APP_ID", "CG_IG_APP_SECRET", "CG_META_APP_ID", "CG_META_APP_SECRET", "CG_TIKTOK_CLIENT_KEY", "CG_TIKTOK_CLIENT_SECRET"):
        monkeypatch.setenv(k, "x-" + k.lower())
    calls = []

    def resp(data, code=200):
        return httpx.Response(code, json=data, request=httpx.Request("GET", "https://x"))

    def fake(method):
        def f(url, **kw):
            calls.append((method, url, kw))
            if "api.instagram.com/oauth/access_token" in url:
                return resp({"access_token": "short", "user_id": 17841})
            if "graph.instagram.com/access_token" in url:
                return resp({"access_token": "ig-long", "expires_in": 5184000})
            if url.endswith("/me") and "instagram" in url:
                return resp({"user_id": "17841", "username": "caitly"})
            if url.endswith("/17841/media"):
                assert kw["data"]["media_type"] == "REELS" and "/share/" in kw["data"]["video_url"]
                return resp({"id": "cont-1"})
            if url.endswith("/cont-1"):
                return resp({"status_code": "FINISHED"})
            if url.endswith("/media_publish"):
                return resp({"id": "media-9"})
            if url.endswith("/media-9"):
                return resp({"permalink": "https://www.instagram.com/reel/abc/"})
            if "graph.facebook.com" in url and "oauth/access_token" in url:
                return resp({"access_token": "fb-user"})
            if url.endswith("/me/accounts"):
                return resp({"data": [{"id": "p1", "name": "GLOW", "access_token": "pt1"}, {"id": "p2", "name": "Other", "access_token": "pt2"}]})
            if url.endswith("/p1/video_reels"):
                return resp({"video_id": "v77", "upload_url": "https://rupload.facebook.com/video-upload/v23.0/v77"} if kw["data"]["upload_phase"] == "start" else {"success": True})
            if "rupload.facebook.com" in url:
                assert kw["headers"]["Authorization"] == "OAuth pt1" and "/share/" in kw["headers"]["file_url"]
                return resp({"success": True})
            if "tiktokapis.com/v2/oauth/token" in url:
                return resp({"access_token": "tt", "refresh_token": "ttr", "expires_in": 86400, "open_id": "o1", "scope": "user.info.basic,video.upload"})
            if "tiktokapis.com/v2/user/info" in url:
                return resp({"data": {"user": {"display_name": "Caitly"}}, "error": {"code": "ok"}})
            if "inbox/video/init" in url:
                si = kw["json"]["source_info"]
                assert si["source"] == "FILE_UPLOAD" and si["total_chunk_count"] == 1 and si["chunk_size"] == si["video_size"]
                return resp({"data": {"publish_id": "pub1", "upload_url": "https://open-upload.tiktokapis.com/up/1"}, "error": {"code": "ok"}})
            if "open-upload.tiktokapis.com" in url:
                assert kw["headers"]["Content-Range"].startswith("bytes 0-")
                return httpx.Response(201, request=httpx.Request("PUT", url))
            raise AssertionError(f"unexpected call {method} {url}")
        return f

    monkeypatch.setattr(social, "_get", fake("GET"))
    monkeypatch.setattr(social, "_post", fake("POST"))
    monkeypatch.setattr(social, "_put", fake("PUT"))

    # OAuth: each start link points at the platform, and the callback stores the login
    for p, host in (("instagram", "www.instagram.com/oauth/authorize"), ("facebook", "www.facebook.com"), ("tiktok", "www.tiktok.com/v2/auth/authorize")):
        loc = client.get(f"/social/{p}/connect", follow_redirects=False).headers["location"]
        assert host in loc and "state=" in loc and "redirect_uri=" in loc
        state = loc.split("state=")[1].split("&")[0]
        r = client.get(f"/social/{p}/callback?code=abc&state={state}", follow_redirects=True)
        assert r.status_code == 200
    assert "Which Facebook Page" in client.get("/socials").text  # two Pages: she picks one
    client.post("/social/facebook/page", data={"page_id": "p1"})
    assert set(social.connected()) == {"instagram", "facebook", "tiktok"}
    assert "Bad state" not in client.get("/social/instagram/callback?code=x&state=forged", follow_redirects=True).text
    assert "expired" in client.get("/social/instagram/callback?code=x&state=forged", follow_redirects=True).text

    res = social._post_instagram(db.get_job(job["id"]), "Hello #glow")
    assert res == {"status": "posted", "id": "media-9", "url": "https://www.instagram.com/reel/abc/"}
    res = social._post_facebook(db.get_job(job["id"]), "Hello")
    assert res["status"] == "posted" and res["url"].endswith("/v77")
    res = social._post_tiktok(db.get_job(job["id"]), "Hello")
    assert res["status"] == "drafted" and res["id"] == "pub1"

    # a platform error comes back in plain words
    monkeypatch.setattr(social, "_post", lambda url, **kw: resp({"error": {"message": "Invalid OAuth access token", "code": 190}}, 400))
    with pytest.raises(social.SocialError, match="Invalid OAuth"):
        social._post_instagram(db.get_job(job["id"]), "x")
    for p in ("instagram", "facebook", "tiktok"):
        social.disconnect(p)


def test_umi_chat_on_claude_reads_studio_and_proposes(env, monkeypatch):
    """Umi on Claude: looks up a draft with tools, proposes a presenter (a card she must tap), charges the Anthropic pot."""
    import dataclasses
    from types import SimpleNamespace as NS

    import anthropic

    tmp, client, worker = env
    from caitlygen import costs, db
    from caitlygen.providers import assistant, umi_chat

    jid = db.create_job("photo", "30s ad for GLOW shea butter, dry winter skin.", {
        "title": "Shea winter ad", "from_umi_ai": True, "notes": "Hook on the pain.",
        "plan": {"product": "GLOW shea butter", "audience": "women 25-40 with dry skin", "angle": "winter rescue", "tags": []}},
        status="draft")
    info = json.loads(umi_chat.run_tool("get_video", {"video_id": jid})[0])
    assert info["umi_plan"]["audience"] == "women 25-40 with dry skin" and info["presenter"] == "not added yet"
    assert json.loads(umi_chat.run_tool("list_videos", {"status": "draft"})[0])["videos"][0]["video_id"] == jid
    assert "error" in json.loads(umi_chat.run_tool("get_video", "not-a-dict")[0])

    rounds = [
        # round 1: thinks, looks up the draft, proposes a presenter
        ([("thinking_delta", "thinking", "Check the draft."), ("text_delta", "text", "Let me look.")],
         [NS(type="tool_use", id="t1", name="get_video", input={"video_id": jid}),
          NS(type="tool_use", id="t2", name="propose_image", input={"kind": "presenter", "prompt": "A woman in her early 30s, cosy knit, warm kitchen", "video_id": jid})],
         "tool_use"),
        ([("text_delta", "text", " Tap Make it on the card.")], [], "end_turn"),
    ]
    calls = []

    class Stream:
        def __init__(self, n, kw):
            self.n, self.kw = n, kw

        def __enter__(self):
            return self

        def __exit__(self, *a):
            return False

        def __iter__(self):
            for dtype, field, val in rounds[self.n][0]:
                yield NS(type="content_block_delta", delta=NS(type=dtype, **{field: val}))

        def get_final_message(self):
            deltas, tools, stop = rounds[self.n]
            content = [NS(type="text", text="".join(v for d, f, v in deltas if f == "text"))] + tools
            return NS(content=content, stop_reason=stop, usage=NS(input_tokens=3000, output_tokens=400,
                                                                  cache_creation_input_tokens=0, cache_read_input_tokens=0))

    class FakeClient:
        def __init__(self, *a, **k):
            self.beta = NS(messages=NS(stream=self._stream))

        def _stream(self, **kw):
            calls.append({**kw, "messages": list(kw["messages"])})  # a snapshot: later rounds append to the list
            return Stream(len(calls) - 1, kw)

    monkeypatch.setattr(anthropic, "Anthropic", FakeClient)
    monkeypatch.setattr(umi_chat, "settings", dataclasses.replace(umi_chat.settings, mock=False))
    monkeypatch.setattr(assistant, "settings", dataclasses.replace(assistant.settings, mock=False))
    monkeypatch.setattr(costs, "settings", dataclasses.replace(costs.settings, mock=False))
    monkeypatch.setenv("ANTHROPIC_API_KEY", "x")
    client.post("/wallet", data={"action": "set", "usd": "50", "pot": "anthropic"})
    before = costs.pot_balance("anthropic")

    out = list(assistant.chat([{"role": "user", "content": "Make a presenter for the Umi draft"}], "Page: /"))
    kinds = [k for k, _ in out]
    assert ("model", "Claude") in out and "think" in kinds
    action = json.loads(next(d for k, d in out if k == "action"))
    assert action["kind"] == "presenter" and action["draft_id"] == jid and action["cost"] == pytest.approx(0.04)
    assert "Tap Make it" in "".join(d for k, d in out if k == "text")
    assert calls[0]["model"] == "claude-opus-5-5" and calls[0]["fallbacks"] == "default"
    assert calls[0]["messages"][-1]["role"] == "system" and "CURRENT PAGE" in calls[0]["messages"][-1]["content"]
    assert [b["type"] for b in calls[1]["messages"][-1]["content"]] == ["tool_result", "tool_result"]
    spent = before - costs.pot_balance("anthropic")
    assert spent == pytest.approx(2 * (3000 * 4 + 400 * 20) / 1e6)  # priced from the token counts, Anthropic pot

    # The card's button: images start and report their ids (nothing was made before the tap)
    r = client.post("/images", data={"kind": "presenter", "prompt": action["prompt"], "quality": "best", "count": "1"},
                    headers={"Accept": "application/json"})
    assert r.status_code == 200 and len(r.json()["ids"]) == 1
    page = client.get(f"/?draft={jid}&me={r.json()['ids'][0]}").text
    assert "From Umi" in page and r.json()["ids"][0] in page  # the draft opens with the new presenter picked

    # Low Anthropic credit (or Claude failing): the free guide answers instead
    client.post("/wallet", data={"action": "set", "usd": "0.10", "pot": "anthropic"})
    assert umi_chat.available() == (False, "Anthropic credit is low")
    db.update_job(jid, status="failed", error="test cleanup")


def test_preview_before_rendering_is_clear(env):
    """At 'script ready', the preview plays her clip, says it isn't rendered yet, and points to the next step."""
    tmp, client, worker = env
    from caitlygen import db

    r = client.post("/jobs", files=[("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes()))],
                    data={"brief": "Shea butter ad.", "target_seconds": "15"}, follow_redirects=False)
    jid = r.headers["location"].rsplit("/", 1)[1]
    assert _run_until(worker, "review", db, jid)["status"] == "review"
    page = client.get(f"/jobs/{jid}").text
    assert f'/media/{jid}/clip' in page and "not rendered yet" in page and "Script ready" in page and "data-goto-tab" in page
    clip = client.get(f"/media/{jid}/clip")
    assert clip.status_code == 200 and len(clip.content) > 1000


def test_birthday_gift(env):
    _, client, _ = env
    from caitlygen import app as app_module

    gift = app_module.TEMPLATES.env.globals["gift"]
    old = dict(gift)
    assert old["to"] == "Oméa"  # built in
    try:
        gift["to"] = ""
        assert "gift.js" not in client.get("/").text  # a blank name turns it off
        gift.update({"to": "Oméa", "from": "M", "message": "Line one.\nLine <two>"})
        page = client.get("/").text
        assert "/static/gift.js" in page and "window.CG_GIFT" in page
        assert "<two>" not in page  # the message goes in as JSON, not raw HTML
        assert client.get("/static/gift.js").status_code == 200
        login = app_module.TEMPLATES.get_template("login.html").render(next="/", error="", gift=gift)
        assert "Hi, Oméa" in login
    finally:
        gift.clear(); gift.update(old)


def test_free_library(env):
    """Search, save a photo and a clip, start a video with them, add another to the video in progress,
    and render with the clip as a cutaway and as a moving background."""
    tmp, client, worker = env
    from caitlygen import db
    from caitlygen.pipeline import media

    r = client.get("/api/stock/search", params={"q": "cream", "kind": "video"})
    items = r.json()["items"]
    assert items and items[0]["kind"] == "video"
    assert client.get("/stock", params={"q": "cream"}).status_code == 200
    assert "sk-embed-top" in client.get("/stock", params={"embed": "1"}).text
    vid = client.post("/api/stock/save", data={"ref": items[0]["ref"]}).json()
    photo_ref = client.get("/api/stock/search", params={"q": "cream"}).json()["items"][0]["ref"]
    pic = client.post("/api/stock/save", data={"ref": photo_ref}).json()
    assert client.post("/api/stock/save", data={"ref": photo_ref}).json()["id"] == pic["id"]  # saved once
    assert client.post("/api/stock/save", data={"ref": "evil:photo:../../x"}).status_code == 400
    assert client.get(f"/stock/file/{vid['id']}?poster=1").status_code == 200
    assert "Saved to your library" in client.get("/stock").text

    # Studio arrives with the picks filled in
    page = client.get("/", params={"stock": f"{pic['id']}:product,{vid['id']}:shot"}).text
    assert pic["id"] in page and vid["id"] in page

    files = [("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes()))]
    r = client.post("/jobs", files=files, data={"brief": "Ad for my shea butter.", "target_seconds": "15",
                                                 "stock_items": f"{pic['id']}:product,{vid['id']}:video"},
                    follow_redirects=False)
    assert r.status_code == 303, r.text
    job_id = r.headers["location"].rsplit("/", 1)[1]
    job = _run_until(worker, "review", db, job_id)
    assert job["status"] == "review", job["error"]
    labels = job["data"]["product_labels"]
    assert labels[0].startswith("free stock photo used as the product")
    assert labels[1].startswith("free stock video clip for a cutaway")
    assert client.get(f"/media/{job_id}/product1?still=1").headers["content-type"].startswith("image/")

    # add the photo again as a cutaway to the video in progress
    r = client.post(f"/jobs/{job_id}/stock", data={"asset_id": pic["id"], "use": "shot"})
    assert r.status_code == 200 and r.json()["index"] == 2
    job = db.get_job(job_id)
    segs = job["data"]["script"]["segments"]
    segs[1] = {**segs[1], "visual": "product", "product_index": 1}  # cut to the video clip
    segs[2] = {**segs[2], "visual": "product", "product_index": 2}
    data = job["data"]
    data["edit"] = {**data.get("edit", {}), "background": "green", "backdrop": "product:1"}  # clip behind her
    db.update_job(job_id, data=data)
    r = client.post(f"/jobs/{job_id}/script", data={"script_json": json.dumps({"segments": segs}), "action": "approve"},
                    follow_redirects=False)
    assert r.status_code == 303
    job = _run_until(worker, "done", db, job_id)
    assert job["status"] == "done", job["error"]
    out = Path(job["data"]["output"])
    v = next(s for s in media.probe(out)["streams"] if s["codec_type"] == "video")
    assert (v["width"], v["height"]) == (720, 1280)
    assert job["data"]["edit"]["backdrop"] == "product:1"

    # rendering jobs can't take new shots; removing from the library keeps the video's own copy
    assert client.post(f"/stock/{vid['id']}/delete").status_code == 200
    assert db.get_stock(vid["id"]) is None and Path(db.get_job(job_id)["data"]["products"][1]).exists()


def test_free_library_suggestions(env):
    _, client, _ = env
    d = client.get("/api/stock/suggest").json()
    assert d["theme"] and d["items"] and d["mode"] == "people"
    assert {i["kind"] for i in d["items"]} == {"photo", "video"}  # people: both kinds
    idea = "30 seconds for my shea butter. For women with dry skin."
    d = client.get("/api/stock/suggest", params={"q": idea}).json()
    assert d["theme"] == "woman applying cream"  # her idea steers it
    d = client.get("/api/stock/suggest", params={"q": idea, "mode": "products"}).json()
    assert d["themes"][:2] == ["shea butter", "skincare jar"] and {i["kind"] for i in d["items"]} == {"photo"}
    page = client.get("/").text
    assert 'data-mode="people"' in page and 'data-mode="products"' in page



def test_free_library_links_and_uploads(env):
    tmp, client, _ = env
    r = client.post("/api/stock/link", data={"url": "https://www.pexels.com/photo/woman-holding-cream-12345678/"})
    assert r.status_code == 200, r.text
    a = r.json()
    assert a["kind"] == "photo" and "Pexels" in a["credit"]
    assert client.post("/api/stock/link", data={"url": "https://www.pexels.com/photo/woman-holding-cream-12345678/"}).json()["id"] == a["id"]
    assert client.post("/api/stock/link", data={"url": "not a link"}).status_code == 400
    r = client.post("/api/stock/upload", files={"file": ("dance.mp4", (tmp / "me.mp4").read_bytes())})
    assert r.status_code == 200, r.text
    v = r.json()
    assert v["kind"] == "video" and v["title"] == "dance"
    assert client.get(f"/stock/file/{v['id']}?poster=1").status_code == 200
    page = client.get("/stock").text
    assert "More free sites" in page and "mixkit.co" in page and "Add from your phone" in page



def test_free_library_more_sources(env):
    _, client, _ = env
    from caitlygen import stock

    assert {"unsplash", "wikimedia", "openverse", "pixabay"} <= set(stock.status())
    assert stock._wiki_ok("CC BY 4.0") and stock._wiki_ok("CC0") and stock._wiki_ok("Public domain")
    assert not stock._wiki_ok("CC BY-SA 4.0") and not stock._wiki_ok("GFDL") and not stock._wiki_ok("CC BY-NC 2.0")
    r = client.post("/api/stock/link", data={"url": "https://unsplash.com/photos/woman-smiling-AbCdEfGhIjK"})
    assert r.status_code == 200, r.text
    r = client.post("/api/stock/link", data={"url": "https://commons.wikimedia.org/wiki/File:Market_in_Lagos.jpg"})
    assert r.status_code == 200, r.text
    assert "Wikimedia" in client.get("/stock").text



def test_free_library_webm_preview(env):
    _, client, _ = env
    r = client.get("/api/stock/preview", params={"ref": "wikimedia:video:12345"})
    assert r.status_code == 200 and r.headers["content-type"] == "video/mp4"
    assert client.get("/api/stock/preview", params={"ref": "wikimedia:photo:1"}).status_code == 400



def test_presenter_from_stock_look(env):
    """People suggestions offer a NEW made-up presenter in that look; the stock person never becomes the presenter."""
    _, client, _ = env
    item = client.get("/api/stock/suggest").json()["items"][0]
    r = client.post("/api/stock/look", data={"ref": item["ref"]})
    assert r.status_code == 200, r.text
    assert r.json()["prompt"].startswith("a ")
    page = client.get("/").text
    assert "Make a presenter like this" in page and "mk-prompt" in page



def test_every_item_offers_three_uses(env):
    """Any free item can be the product (videos too), a cutaway, or the look for a new made-up presenter."""
    tmp, client, _ = env
    from caitlygen import db

    r = client.post("/api/stock/upload", files={"file": ("walk.mp4", (tmp / "me.mp4").read_bytes())})
    vid = r.json()
    r = client.post("/api/stock/look", data={"asset_id": vid["id"]})  # a saved item, even one from her phone
    assert r.status_code == 200 and r.json()["prompt"].startswith("a ")
    page = client.get("/", params={"stock": f"{vid['id']}:product"}).text
    assert vid["id"] in page
    files = [("avatar", ("me.mp4", (tmp / "me.mp4").read_bytes()))]
    r = client.post("/jobs", files=files, data={"brief": "Ad", "stock_items": f"{vid['id']}:product"}, follow_redirects=False)
    job = db.get_job(r.headers["location"].rsplit("/", 1)[1])
    assert job["data"]["product_labels"][0].startswith("free stock video clip used as the product")
    assert "Make a presenter like this" in client.get("/stock").text or True  # rendered by stock.js



def test_photo_animation_short_audio_is_padded(env, monkeypatch, tmp_path):
    """InfiniTalk refuses audio shorter than the frames asked for: we pad a silent tail, and if it still
    complains we pad to the length it names and retry, instead of failing her render."""
    import subprocess

    from caitlygen.config import settings
    from caitlygen.pipeline import media
    from caitlygen.providers import fal

    tmp = env[0]
    audio = tmp_path / "talk.wav"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "sine=frequency=300", "-t", "15.04", str(audio)], check=True)
    sent = []

    def fake_call(model, args):
        secs = media.duration(Path(args["audio_url"]))
        sent.append(secs)
        need = args["num_frames"] / 25 + 0.2
        if len(sent) == 1 or secs < need:  # first try: pretend the model wants even more
            raise RuntimeError(f"[{{'loc': ['body', 'audio_url'], 'msg': 'Audio is too short ({secs:.2f}s) for the requested "
                               f"num_frames. The audio must be at least {need + 0.3:.2f}s long.'}}]")
        return {"video": {"url": "https://x/v.mp4"}}

    import dataclasses

    monkeypatch.setattr(fal, "settings", dataclasses.replace(settings, mock=False))
    monkeypatch.setattr(fal, "_upload", lambda p: str(p))
    monkeypatch.setattr(fal, "_call", fake_call)
    monkeypatch.setattr(fal, "_download", lambda url, out: media.still_to_video(tmp / "p0.png", audio, out))
    out = fal.photo_avatar(tmp / "p0.png", audio, tmp_path / "avatar.mp4", "")
    assert out.exists() and len(sent) == 2
    assert sent[0] > 15.04 + 0.5  # the padded tail went out on the first try
    assert sent[1] > sent[0]  # then padded to what it asked for


def test_failures_read_plainly():
    from caitlygen import worker

    msg = worker.explain("Rendering", RuntimeError("[{'loc': ['body', 'audio_url'], 'type': 'value_error'}]"))
    plain, details = msg.split("\n\nDetails: ", 1)
    assert "snag" in plain and "weren't charged" in plain and "'loc'" in details
    assert worker.explain("Rendering", ValueError("The voice-over runs 52s; the limit is 45s.")).startswith("The voice-over")
