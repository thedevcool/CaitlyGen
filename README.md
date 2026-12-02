# CaitlyGen

Your own small HeyGen for UGC ads. You upload yourself (a video or a photo) and your product photos, then type or record roughly what you want. CaitlyGen writes the script, lets you edit it, renders the video, and emails you when it's done.

## How a video is made

```
 you upload                     CaitlyGen                                   you get
 ──────────                     ─────────                                   ───────
 video or photo of you ─┐
 product photos ────────┼─► 1. Script   AI reads your brief + photos    ─► script to edit
 brief / voice note ────┘      (voice notes are transcribed by Whisper)       (approve when happy)
                                     │
                               2. Voice   Chatterbox clones your voice from your video
                                     │    (or a voice sample) and reads each line
                               3. Lips    Video: LatentSync re-syncs your own footage to the new voice
                                     │    Photo: InfiniTalk animates the picture
                               4. Edit    ffmpeg: your talking shots + product cutaways with a slow
                                     │    push-in + TikTok-style captions, 720x1280
                               5. Email ─────────────────────────────────────► "your video is ready"
```

The voice, lip and transcription models are open source (Chatterbox, LatentSync, InfiniTalk, Whisper). CaitlyGen runs them on [fal.ai](https://fal.ai), which bills per use, so you don't need a GPU. All editing runs locally with ffmpeg and costs nothing.

## The $10

| Step | Digital twin (you upload a video) | Photo avatar (you upload a photo) |
|---|---|---|
| Script (AI, with your photos) | ~$0.10 | ~$0.10 |
| Voice-note transcription (if used) | ~$0.02 | ~$0.02 |
| Voice clone + speech, 30s | ~$0.02 | ~$0.02 |
| Lip-sync / animation | $0.20 flat up to 40s | ~$0.20 per second on camera (~$4 for 20s) |
| Online research (on by default) | ~$0.20 | ~$0.20 |
| Learning from your edits and ratings | ~$0.04 each | ~$0.04 each |
| Director instructions (optional) | ~$0.03 each | ~$0.03 each |
| AI music track (optional) | ~$0.03 each | ~$0.03 each |
| AI background cut-out (optional) | ~$0.02/s on camera, once | ~$0.02/s on camera, once |
| Re-exporting after edit-only changes | $0 | $0 |
| Editing, captions, product shots | $0 | $0 |
| Hosting (your computer) and email (Gmail) | $0 | $0 |
| **30-second video** | **≈ $0.55** | **≈ $4.50** |
| AI scene shots (optional, 2 per video) | +$0.08 | +$0.08 |

Images on the Images page: about **$0.04** each (Best or from a product photo), **$0.003** each as a Draft.

So **$10 is about 18 digital-twin videos with research, or 2 photo-avatar videos.** Turn research off and it's about 25. Upload a 10–30s clip of yourself talking to camera whenever you can. It looks more real and costs a tenth as much.

## Paying: once, up front

There is no subscription. The AI work is billed by the two providers from prepaid credit, so you pay once:

| Where | What it pays for | Suggested |
|---|---|---|
| [fal.ai](https://fal.ai) > Billing | voice, lip-sync, photo animation, transcription | $7 |
| [console.anthropic.com](https://console.anthropic.com) > Billing | script writing (~$0.10 a script) | $3 (or their minimum) |

Leave **auto-reload off** on both, so neither can charge you again without you choosing to. When the credit is used up, calls stop. Nothing surprises you.

CaitlyGen keeps a matching **wallet with two pots**, one per provider, because you prepay them separately:

| Pot | Pays for |
|---|---|
| **fal.ai** | voice, lip-sync, photo animation, images, music, AI cut-outs, voice notes |
| **Anthropic** | scripts, online research, the Director, learning updates |

- Every paid step comes out of the pot that pays for it, at list price, and is listed (tagged by pot) on the **Credit** page (tap the balance at the top). The top bar shows whichever pot is closest to running out.
- **You get an email every time it goes down.** One email per finished video says what it cost and what's left in both pots. Extra alerts go out when a pot drops below 50%, 25% and 10%.
- Nothing paid starts if its pot can't cover it ("only $0.20 of fal.ai credit is left"); work paid by the other pot carries on.
- `CG_MAX_JOB_USD` caps any single video.
- On first start the fal.ai pot gets `CG_STARTING_CREDIT_FAL` (or `CG_STARTING_CREDIT_USD`, default $10) and the Anthropic pot `CG_STARTING_CREDIT_ANTHROPIC` if set. A pot with no balance set is counted but not enforced, and the Credit page asks you to **Set** it.
- When you top up, record it on that pot. If a provider's dashboard shows a slightly different amount left, use **Set** on that pot to match it.
- Upgrading from the single-pot wallet: the old balance becomes the fal.ai pot and past spending is sorted by provider; set the Anthropic pot once.

The wallet is CaitlyGen's own estimate; fal.ai and Anthropic are what actually charge you, and their dashboards are the final word. Prices are list prices as of November 2026 and change. CaitlyGen's figures are in `caitlygen/config.py` (`Prices`), and each can be overridden from `.env`.

## Set up (about 10 minutes)

You need Python 3.10+ and ffmpeg (`brew install ffmpeg`, `sudo apt install ffmpeg`, or `winget install ffmpeg`).

```bash
cd CaitlyGen
python -m venv .venv && source .venv/bin/activate   # Windows: .venv\Scripts\activate
pip install -r requirements.txt
cp .env.example .env
```

Fill in `.env`:

1. **`ANTHROPIC_API_KEY`**: from console.anthropic.com. Writes the scripts.
2. **`FAL_KEY`**: from fal.ai, under Dashboard > Keys. Add your credit (see *Paying* above).
3. **Email**: `CG_NOTIFY_EMAIL` is where notices go. `SMTP_USER` and `SMTP_PASSWORD` are a Gmail address and a Gmail *app password* (Google Account > Security > 2-Step Verification > App passwords).

Run it:

```bash
uvicorn caitlygen.app:app --host 0.0.0.0 --port 8000
```

Open http://localhost:8000.

### Try it free first

`CG_MOCK=1` runs the whole flow (upload, script page, render, download) with a placeholder script, a tone instead of a voice, and no lip movement. No keys are needed and nothing is spent. It checks that your setup works.

```bash
CG_MOCK=1 uvicorn caitlygen.app:app --port 8000
python -m pytest -q tests    # end-to-end test in mock mode
```

## Using it

1. **You**: a 10–60s video of you talking to camera, in good light, face visible, phone held upright. Or a photo.
2. **Products**: up to 6 photos. Clear shots on a plain background work best. These become the cutaways.
3. **Brief**: type it, tap **Record voice note**, or both. For example: "30s ad for my shea butter, for women with dry skin, it's handmade and unscented, end with 'order on Instagram'."
4. **Write my script**. When it's ready you get an email. On the script page you can rewrite lines, choose what's on screen for each line (you or a product photo), reorder, add or remove lines, and watch the length and cost estimate update.
5. **Approve & render**, then go rest. An email arrives with the link when it's done. Download the MP4.

Tick **Render straight away** to go from upload to finished video without reviewing.

### The Director

On the script page, the **Director** box takes plain instructions, like you'd give a human editor:

> "Punchier hook, make it 20 seconds, karaoke captions, warm look, then render."

It rewrites, shortens, reorders or re-shoots lines (you or a product photo), changes any edit setting, replies with what it did, and starts the render if you asked. It follows your Learning playbook and only uses facts already in the brief and script. One-tap suggestions sit under the box. Each instruction costs about $0.03. Script changes it makes count as edits, so CaitlyGen learns from them too.

### Editing (the CapCut-style part)

The **Edit** panel under the script, which the Director can also set:

| Control | Options |
|---|---|
| Captions | Bold pop, Karaoke (words fill as spoken), Clean, Boxed, Off; lower or middle |
| Look | Natural, Warm, Crisp, Moody, Mono colour grades |
| Pace | Normal, Brisk (1.1×), Fast (1.2×), pitch unchanged |
| Hook title | Big boxed text over the first ~3 seconds (the writer suggests one) |
| End card | Call-to-action card over the last ~3 seconds |
| Punch-in zooms | Alternates tight and wide framing on talking lines (jump-cut feel) |
| Flash cuts | Quick white flash into each new shot |
| Progress bar | Thin bar along the top that fills as the video plays |
| Music | Upload your own or licensed track; it dips under your voice automatically and fades out |

Every render is loudness-normalised for social (−14 LUFS).

**Re-exports are free.** Voice lines and the lip-synced footage are cached under a fingerprint of what made them. Change captions, look, music, titles or effects and re-render: only ffmpeg runs, and it costs $0. Change one line, and only that line's voice and the on-camera footage are made again. The bar at the bottom of the script page shows the real cost as you edit, including "free re-export" when nothing new needs making.

**Per line**, under each line of the script:

- **Transition in**: Cut, Fade, Slide, Slide up, Zoom, Whip, Wipe, Dissolve, Circle. Your voice never drifts out of sync: the outgoing shot's last frame is held under the transition, so timings stay exact.
- **Hold**: +0.5s or +1s of pause after a line, to let a product shot breathe.
- **Sticker**: Arrow, Circle (rings the thing you're pointing at), Star, Heart, Tick, Sparkle, or a **Text badge** with your words; five positions; pops in and wiggles. They're vector drawings, so they stay crisp and need no fonts or images.
- **Sound effect** at the start of the line: Whoosh, Pop, Ding, Click, Boom. CaitlyGen synthesises them itself, so there are no licences to worry about. You hear a preview when you pick one.

**Timeline**: drag shots on the timeline to reorder them, on desktop or phone. Blocks widen with holds and show ♪ for a sound, ★ for a sticker, and a warm edge for a transition.

**Background (green screen)**:
- **Green screen / Blue screen**: filmed in front of one? It's keyed out with spill removal, free.
- **AI cut-out**: removes the background from any footage (BiRefNet on fal.ai, about $0.02 per second on camera, paid once and then cached).
- Behind you: your own footage blurred (portrait mode), any product photo, or a colour (black, white, cream, blush, sky, sage). Switching backdrops later is free.

**Music library**: every track you upload or generate is kept and reusable across videos, with a ▶ preview.
- **Make a royalty-free track** from a mood (Upbeat pop, Chill lo-fi, Afrobeats, Amapiano, Acoustic, Cinematic, Hip-hop, Luxe house), plus anything specific you type. It's instrumental, about 40 seconds, CassetteAI on fal.ai, about $0.03 a track.
- CaitlyGen doesn't ship a library of commercial songs: you'd need the rights to post them in ads. Generated or your own licensed tracks are safe to use.

The Director knows all of these: "slide into line 2 with a whoosh, put an arrow on the product shot, green screen me onto photo 2".

### Library: projects, versions and scenes

- **Projects**: pick or create a project on the new-video page (for example, "Shea butter launch"). The **Library** lists every project; videos without one sit in **Unsorted**. Rename a project by clicking its name.
- **Versions**: every render is kept. Re-rendering with a new caption style or look adds v2, v3 and so on instead of overwriting. Play any version in place, download it, or delete it. Delete the newest one and the previous version becomes the main video again.
- **Scenes**: each shot of the latest render is saved as its own clip with the voice but no captions, look or music, so you can re-cut it in CapCut or anywhere else. AI scene stills used in the video are listed too.
- **Downloads**: any single version or scene, **Download video + all scenes (.zip)** per video, and **Download all (.zip)** per project (the latest version of each video).
- **Delete**: a version, a scene, a whole video (from its page or the ⋯ menu in the project), or a whole project. You can delete only the project and keep its videos (they move to Unsorted), or delete it with everything in it. What a deleted video cost stays in your spending history.
- **Move** a video to another project from the ⋯ menu or its page.

### Research

With **Research it online** on, the AI searches the web for your product before writing (up to 4 searches): what it is, key facts, why people buy it, common doubts, hook ideas and claims to avoid. It reads the brand and name off your product photos. The script uses those notes, and your brief wins if they disagree. On the script page, **What the research found** shows the notes and the sources they came from.

Research uses the Anthropic API's built-in web search, so there is no other search service or key. If it fails (for example, if web search isn't enabled for your Anthropic organisation, which an admin can switch on in the Anthropic Console), the script is written from your brief alone and the page says why.

Research is only for facts. CaitlyGen never takes images from the web for your videos, because you don't own them.

### Images

The **Images** page makes stills for your videos:

- **Presenter**: a realistic person filming themselves, for when you'd rather not be on camera. Use it as "me" and CaitlyGen animates it.
- **Product scene**: your exact product in a real-life setting (in hand, on a shelf, in use). The label and colours are kept from your photo.
- **Studio clean-up**: a plain or messy product photo turned into a clean studio shot.
- **Anything**: describe any shot, optionally from a product photo.

Product photos you upload with a video are saved to the gallery automatically. In the gallery, tap ☺ to use an image as the presenter, ▣ to add it as a product, and **New video with these** to start a video from them. ✦ puts that product into a new scene.

On the new-video page, **AI scene shots** makes two lifestyle shots of your product before the script is written, so the script can cut to them. They're marked ✦ in the script editor.

Image models: Nano Banana for realistic stills and edits that keep the product exact, FLUX schnell for cheap drafts (both on fal.ai). Change them with `CG_MODEL_IMAGE_BEST`, `CG_MODEL_IMAGE_EDIT` and `CG_MODEL_IMAGE_FAST`.

### Learning: it gets better the more you use it

CaitlyGen learns your taste from two things:

- **Your edits.** When you approve a script you changed, it compares its draft with your version: the hook you rewrote, the lines you cut, the words you always add, how you close.
- **Your results.** On every finished video you can tap 👍 or 👎, leave a note, and later add views, likes and sales or DMs after posting. Results count more than edits.

Each time, it updates a short **playbook** of lessons (about $0.04). Every new script is written with that playbook plus your best-performing past scripts as references for voice and rhythm. A script page shows "✦ Written with 6 things CaitlyGen learned from you".

The **Learning** page shows the playbook. You can:
- add your own rules (● marked; CaitlyGen never changes them),
- edit or delete any learned lesson (✦ marked; editing one makes it yours),
- see which videos it treats as its best references and what it learned recently,
- pause it, or wipe it and start over.

To be clear about what this is: the AI models aren't retrained. The playbook and your best scripts are memory that's given to the writer every time. That's why it works from the first edit, costs cents, and stays fully under your control.

## On your phone

CaitlyGen is built for the phone first:

- **Install it like an app.** Tap **Install** in the top bar and Umi shows you how, for the device it detects:
  - **iPhone / iPad:** Share → Add to Home Screen → Add, with animated pictures of each tap. Safari, Chrome, Edge and Firefox on iOS each get their own wording.
  - **Android Chrome / Edge:** a one-tap **Install CaitlyGen** button that opens the phone's own install prompt. Samsung Internet and Firefox get their menu steps.
  - **Computer:** one-tap install in Chrome or Edge; File → Add to Dock in Safari on a Mac.
  - From your second visit, Umi offers this once every two weeks until you install. It's also a step in the tour, and the Guide can link to it (`/?install=1`). Once installed, the button and nudges disappear.
  - Under the hood: a web app manifest (icons, shortcuts for New video / Library / Images, preview screenshots), and a service worker that starts the app fast and shows a friendly page when you're offline. It never stores your videos or uploads.
- **Sign in once.** With `CG_PASSWORD` set, you get a CaitlyGen sign-in page instead of the browser's password popup, and stay signed in on that device for 6 months (sign out at `/logout`). Changing `CG_PASSWORD` signs everyone out. Scripts can still use HTTP Basic auth.
- **Bottom tabs** for Studio, Library, Images, Learning and Credit, within thumb reach.
- **Record yourself now** on the new-video page opens the front camera, and the clip drops straight into the frame. **Record a voice note** works the same way for your brief.
- The video page is split into **Video · Script · Edit · Director · Files** tabs, so you work on one thing at a time instead of scrolling one long page. The Save / Render bar floats above the tabs.
- Every button is thumb-sized, timeline shots drag with a finger, and text boxes don't make the page zoom in when you tap them.
- Laptops get the full side-by-side studio layout automatically.

## The apprentice: costs that fall as you use it

A free model (on your own server, or a free hosted one) learns the paid AI's **text jobs** and takes them over gradually. See it under **Learning → Apprentice**.

| Skill | How it saves | Needs RAM? |
|---|---|---|
| Product research | **Memory**: a product you've researched before (same photo or near-identical brief, within 30 days) reuses those notes. Saves ~$0.20. | No |
| Director | **Memory** replays edit-only instructions it has seen before ("karaoke captions"). The **apprentice** learns the rest. Saves ~$0.03 each. | Memory: no. Apprentice: yes |
| Learning | The apprentice learns to update the playbook. ~$0.04 each. | Yes |
| Script drafts | The apprentice learns to write first drafts. ~$0.10 each. | Yes |

**How it takes over, gradually:**
1. **Watching**: the paid AI does the work. The apprentice tries the same task in the background, for free, and is scored against the paid answer.
2. **Trial**: after 8 good rounds it answers about half the requests. The paid AI double-checks half of those, and if they disagree, the paid answer is used.
3. **Trusted**: after 10 good rounds in Trial it answers everything, and the paid AI spot-checks about 1 in 7. If its scores drop, it steps back down by itself.

Scripts are judged by *you*, not by matching the paid model: they reach Trusted once you're editing its drafts about as little as the paid AI's. Each skill can be paused or reset. Money saved shows on the Apprentice and Credit pages. **Download its training examples** exports every paid answer as JSONL, if you ever want to fine-tune a bigger student on a rented GPU.

**What it can't take over:** voice cloning, lip-sync, photo animation, images, music and cut-outs. Those need large video and audio models on a GPU, so they stay on fal.ai. For a video made from your own clip, the apprentice can bring the cost from about $0.55 to about $0.25. Lip-sync ($0.20) and voice (~$0.02) remain.

**Small server? Use the free hosted model** (no RAM or CPU needed). Add to `.env`, then restart:
```ini
APPRENTICE_BACKEND=hosted
```
It practises on a free model on OpenRouter (DeepSeek by default), using the same `ASSISTANT_API_KEY` as the guide chat. These free models are much bigger than one a small server can run, so it usually earns trust faster. Things to know:
- **Daily budget**: OpenRouter's free tier allows about 50 requests a day (about 1000 once you've bought $10 of credit there, and the free models still cost nothing). The apprentice uses at most `APPRENTICE_DAILY_LIMIT` (default 35) so the chat keeps some. A video uses roughly 2–6. When the day's budget is used, or the free model says it's busy, the paid AI answers; nothing stalls.
- **Models**: `APPRENTICE_HOSTED_MODELS` lists free models to try in order. Free model names change over time; if the Apprentice page keeps resting, check the current free ones at openrouter.ai/models (filter by price: free) and update the list.
- **Privacy**: free providers may keep or train on what they're sent (briefs, scripts, notes). Keep secrets out of briefs.
- Any OpenAI-compatible API works: set `APPRENTICE_BASE_URL` and `APPRENTICE_API_KEY` to use a different one.

**Setting up the small model on the server** (optional; memory works without it):
```bash
curl -fsSL https://ollama.com/install.sh | sh
ollama pull qwen2.5:1.5b        # ~1 GB RAM while running; use qwen2.5:0.5b on a 1-2 GB server
```
Then set `APPRENTICE_MODEL` in `.env` if you picked a different size, and restart CaitlyGen. The Apprentice page suggests a size for your server and shows whether it's ready. The model:
- only runs when at least `APPRENTICE_MIN_FREE_MB` (default 1500 MB) is free, and otherwise rests and leaves the work to the paid AI;
- unloads about 90 seconds after use (`APPRENTICE_KEEP_ALIVE`), so Ojaa gets its memory back;
- uses half the CPU cores, and practises in the background one task at a time.

It can't see images, so its script drafts work from the brief, the research notes and the product photo labels. The paid AI sees the photos. The small model is plain text-in, JSON-out, chosen to be reliable at small sizes. A DeepSeek-R1 distill would also work (`APPRENTICE_MODEL=deepseek-r1:1.5b`), but it's slower and less reliable at producing JSON.

## Umi, the in-app chat

The chat button opens **Umi**. With an Anthropic key and credit in the Anthropic pot, it runs on Claude (`claude-opus-5-5`, low effort, cached system prompt) with read-only tools over her studio (videos, drafts and Umi AI's plan for them, projects, playbook) and one proposal tool: `propose_image` shows a card with the prompt and cost, and only her tap starts it. Each message is priced from its token counts and charged to the Anthropic pot ("Umi chat"). Without a key, with less than $0.25 left in that pot, or if Claude can't answer, the free open-source guide answers instead. `CG_ASSISTANT_ENGINE=free` keeps it on the free model; `CG_ASSISTANT_CLAUDE_MODEL` changes the model.

## Socials: post finished videos (TikTok, Instagram, Facebook, WhatsApp)

On a finished video, **Post it** lets you tick platforms; Claude writes a post for each one (about $0.03 from the Anthropic pot: hook-first caption, hashtags, Instagram first comment and alt text, a suggested time, a tip), you edit, then send.

| Platform | How it posts | Set up (Socials page has step-by-step instructions and the exact redirect URL) |
|---|---|---|
| Instagram | Publishes a Reel (Instagram API with Instagram Login) from a signed link to the video | Instagram **Professional (Business)** account; a Meta app with Instagram login; `CG_IG_APP_ID`, `CG_IG_APP_SECRET`. Your own account works as a tester without app review |
| Facebook | Publishes a Reel to a **Page** (Pages API) | A Page you admin; a Meta app with Facebook Login; `CG_META_APP_ID`, `CG_META_APP_SECRET` |
| TikTok | Sends the video to her **TikTok drafts** (Content Posting API, `video.upload`); she pastes the caption and posts in the app | A TikTok for Developers app with Login Kit + Content Posting API; `CG_TIKTOK_CLIENT_KEY`, `CG_TIKTOK_CLIENT_SECRET`; her account as a Sandbox target user |
| WhatsApp, X, others | The phone's share sheet (video + caption; the caption is also copied) | Nothing |

Redirect URLs are `<CG_BASE_URL>/social/<platform>/callback`. Public pages the platforms ask for: `/privacy`, `/terms`, `/data-deletion`. Logins are stored encrypted (key: `CG_SECRET_KEY`, or `data/secret.key`, made on first use) and renewed automatically. `CG_META_GRAPH_VERSION` sets the Graph API version (default `v23.0`).

## Umi AI: send ideas from your chat, read results back (MCP)

CaitlyGen has a private **MCP server** at `https://<your CaitlyGen address>/mcp` (Streamable HTTP, `Authorization: Bearer <token>`), so her Umi AI chat can:

- **send planned ideas as drafts**: `create_draft` (title, brief, project, length, notes, product photos as HTTPS links or base64 including WebP, reference links, product/audience/angle/tags, `source_ref`, `idempotency_key`) and `update_draft` while it's still a draft;
- **find and read videos**: `list_projects`, `list_videos`, `search_videos`, `get_video` (script, captions, versions with `mime_type`, `bytes`, `width`, `height`, signed 24-hour `download_url` / `poster_url`, and `web_url` for renders over 80 MB, plus a thumbnail image), `get_updates` (events since a cursor: created, script_ready, rendered, failed, rated, results_added), `get_portfolio_summary` (structured fields, tags, project and a `memory_note`) and `get_playbook`.

No tool spends money, writes scripts, renders or deletes: she finishes drafts in the studio.

**Photo tools** (free, on the server): `edit_photo` removes a background (IS-Net) and/or upscales 2x or 4x (Real-ESRGAN general x4v3), with a transparent, white or hex-colour background and PNG, WebP or JPEG out; `get_photo_job` picks up results that took longer than 20 seconds. Models are downloaded once from their official GitHub releases into `data/models` (checked against pinned SHA-256s; about 185 MB) and run without PyTorch, through ONNX Runtime. Each job runs alone in its own process and only starts when there is enough free memory (about 0.9 GB for background removal, 0.35 GB for upscaling; `CG_PHOTO_MIN_FREE_MB` overrides) and no video is being written or rendered, so a small shared server isn't squeezed. Photos and results are deleted after 24 hours. Face restoration needs far more memory and isn't offered on a small server. Drafts open at `/videos/<id>` with a **From Umi** banner; finishing one keeps the same id.

Set up (both sides use the same values; keep them out of chat and code):

```ini
CG_MCP_TOKEN=...                 # openssl rand -base64 32  → Umi AI: CAITLYGEN_MCP_TOKEN
CG_UMI_WEBHOOK_URL=https://<portfolio>/api/umi/caitlygen      # optional, instant notices
CG_UMI_WEBHOOK_SECRET=...        # openssl rand -hex 32     → Umi AI: CAITLYGEN_WEBHOOK_SECRET
CG_UMI_CHAT_URL=https://<portfolio>/admin/chat?from=caitlygen&video={video_id}   # optional "Send to Umi" button
```

Webhook deliveries are `POST {delivery_id, event, video_id, at, status, from_umi_ai, source_ref}` with `X-CaitlyGen-Timestamp` (unix seconds) and `X-CaitlyGen-Signature: sha256=<hex HMAC-SHA256 of "<timestamp>.<raw body>">`, retried up to 4 times (re-signed each time). The token can also be created or rotated on **Learning → Umi AI connection**.

## Tour and the Guide

**Tour with Umi.** Umi, the little round mascot, is your tour guide. The first time you open CaitlyGen, a guided tour walks you through everything: a spotlight moves over each part of the screen, with animated cards for the steps you haven't reached yet (script, edit, Director, rendering). It crosses pages: Studio, then Library, Images, Learning and Credit. The first time you open a script, a short page tour explains the timeline, effects, Edit panel, Director, rendering, rating and files. Tap **?** in the top bar to replay it any time; on a video page it replays that page's tour. Keyboard: → next, ← back, Esc to close.

**Guide (chatbot).** The ✦ button in the corner opens a small chat that knows the whole app (from `caitlygen/guide.md`) and what's on your screen: the page, your balance, and on a video page its status, error and render cost. Ask "how do I…", "why did this fail?", or for advice on hooks. It streams its reasoning (tap "Thought for…" to read it) and links you to the right page. Conversations stay in your browser.

It runs on a free, open-source model (DeepSeek), not your credit:

1. Make a free account at openrouter.ai and create a key under Keys.
2. Put it in `.env` as `ASSISTANT_API_KEY=...` and restart CaitlyGen.

By default it uses `deepseek/deepseek-r1-0528:free` (a reasoning model) and falls back to `deepseek/deepseek-chat-v3-0324:free` if that's busy. Free models have daily limits (OpenRouter has listed about 50 requests a day without credit); when it's used up, the Guide says so. Other options, set in `.env`:

- **DeepSeek's own API** (paid, very cheap): `ASSISTANT_BASE_URL=https://api.deepseek.com`, `ASSISTANT_MODELS=deepseek-reasoner`, plus your DeepSeek key.
- **On your own machine** with Ollama (no key, fully private, but slow on a small server): `ASSISTANT_BASE_URL=http://localhost:11434/v1`, `ASSISTANT_MODELS=deepseek-r1:1.5b`.

What you type in the Guide is sent to the model provider you choose. Free endpoints may log prompts, so don't paste passwords or keys into it.

## Free library: free photos and videos

**Images → Free photos & videos** (also **Free library** on Studio and **+ Free photo or video** on a video's Script tab) searches Pexels, Pixabay and Openverse. Pick a result to use it **as the product**, as a **cutaway** between your lines (videos play muted under the voice), or as the **background** behind you (Edit → Background), or to download it. Picks are saved on the server as upright clips (≤30s) or JPEGs so renders never wait on the internet; they cost nothing.

Sources: Pixabay (photos + videos, free key `PIXABAY_API_KEY` from pixabay.com/api/docs), Unsplash (photos, free key `UNSPLASH_ACCESS_KEY` from unsplash.com/developers), Openverse (CC photos, no key), Wikimedia Commons (photos + videos, no key) and Pexels (only with `PEXELS_API_KEY`; Pexels has paused new keys, but Pexels page links pasted into **More free sites** work without one). Only licences free of share-alike/non-commercial terms are offered. Put keys in `.env` and restart. Stock people are deliberately never offered as the presenter: lip-syncing a real stranger into an endorsement breaks the sites' licences and misleads viewers.

## What's new (Umi shows each update)

After an update, returning users get a short Umi tour of what changed (`news` in `static/tour.js`), once, the next time they open Studio; a dot on **?** marks it and **?** → **What's new** replays it. Newcomers see the feature intro instead. To announce a new release, change `NEWS_ID` and the `news` steps in `tour.js` (and bump `tour.js?v=` in `base.html`).

## Umi Pop: a game while it renders

On the rendering screen, **▶ Play Umi Pop while you wait** opens a small match-3 game (written for CaitlyGen, no outside code, no ads). Swap neighbours to line up 3 of a kind; 4 in a line clears the row or column, 5 clears every tile of that kind. It shows the render's progress at the top, and when the video is done a **Your video is ready → Watch it** bar appears instead of the page reloading under her. Best score is kept on the device.

## Giving it as a gift

It's built in for Oméa, so nothing needs setting: the first time the app opens it shows a wrapped present with her name on the tag. A tap unwraps it: confetti, Umi pops out, a music-box Happy Birthday plays (made in the browser, with a mute button), and your card appears. **Open my studio** leads into the feature intro. The sign-in page greets her by name too.

To change the name, message or add your sign-off, set any of these in `.env` and restart:

```
CG_GIFT_TO=Oméa
CG_GIFT_FROM=Your name
CG_GIFT_MESSAGE="First line of your message.\nSecond line.\nThird line."
```

It shows once per device; she can replay it from **?** → **🎁 Birthday surprise**, or `/?gift=1`. Leave `CG_GIFT_TO` blank to turn it off.

## Running it on a small server (next to other apps)

CaitlyGen is light: one Python process, a SQLite file and a `data/` folder. The heavy AI runs on fal.ai. Your server only does the editing with ffmpeg, about a minute of CPU per 30s video, one video at a time.

**Minimum:** 1 CPU core, 1 GB RAM (2 GB is comfortable when sharing), 5 GB free disk, Ubuntu or Debian. Check with `nproc`, `free -h` and `df -h`.

**Sharing the server with another app is fine.** CaitlyGen is set up to stay out of the way:

- It listens on its own local port (8100), behind nginx on its own subdomain. Your other app's port and domain are untouched.
- ffmpeg runs one thread at a low CPU priority (`CG_FFMPEG_THREADS=1`, `nice`), and systemd gives it a small CPU share (`CPUWeight=30`). When your other app is busy, it gets the CPU first, and CaitlyGen's render just takes a bit longer.
- systemd caps CaitlyGen's memory at 900 MB, so it can't push your other app out of RAM.
- Only one video renders at a time.

Install (Ubuntu/Debian):

```bash
git clone https://github.com/<you>/CaitlyGen.git && cd CaitlyGen
sudo bash deploy/install.sh          # ffmpeg, Python venv, a 'caitlygen' system user, systemd service
sudo nano /opt/caitlygen/.env        # keys, email, CG_PASSWORD, CG_BASE_URL=https://caitlygen.yourdomain.com
sudo systemctl start caitlygen
```

Then point a subdomain at the server and add the nginx site in `deploy/nginx-caitlygen.conf` (with `certbot` for free HTTPS). If your other app already uses port 8100, change the port in `deploy/caitlygen.service` and the nginx file.

- Set **`CG_PASSWORD`**, so nobody else can spend your credit.
- Set **`CG_BASE_URL`** to the public address, so email links work.
- Uploads and videos live in `/opt/caitlygen/data`. Delete old job folders there if disk gets tight.

## Layout

```
deploy/               install script, systemd service, nginx site
caitlygen/
  app.py              web pages and upload handling
  worker.py           background thread: one job at a time
  config.py           settings, model IDs, prices
  costs.py            estimates, the prepaid wallet, balance alerts
  learning.py         self-learning playbook from edits and results
  apprentice.py       small local model that learns the paid AI's text jobs; memory
  music.py            music library: uploads and AI-generated tracks
  vault.py            video gallery: versions, scenes, zips, deleting
  guide.md            what the in-app Guide knows about the app (edit to teach it)
  providers/assistant.py  Guide chatbot (DeepSeek via any OpenAI-compatible API)
  static/tour.js      guided tour; static/chat.js  Guide chat widget
  db.py               SQLite: jobs, top-ups, spend ledger
  notify.py           email over SMTP
  providers/llm.py    script writer and director (Anthropic API, structured output)
  providers/research.py online research (web search)
  providers/fal.py    Whisper, Chatterbox, LatentSync, InfiniTalk, Nano Banana, FLUX on fal.ai, + mock versions
  pipeline/images.py  image studio: presets, gallery, background generation
  pipeline/steps.py   prepare (brief -> script) and render (script -> video)
  pipeline/media.py   ffmpeg editing
  pipeline/captions.py caption styles, hook title, end card
  pipeline/edit.py    edit settings and the render cache (free re-exports)
tests/                end-to-end test in mock mode
```

To swap a model, change its ID in `.env` (`CG_MODEL_TTS`, `CG_MODEL_LIPSYNC`, `CG_MODEL_PHOTO_AVATAR`, `CG_MODEL_TRANSCRIBE`, `CG_MODEL_LLM`). Its input fields are set in one function per model in `providers/fal.py`.

## Known limits

- The fal.ai calls were written against fal's published model pages but have not yet been run with a real key. If fal rejects a field, the job fails with fal's error on the job page, and the fix is one line in `providers/fal.py`.
- Lip-sync quality depends on your source clip. Front-facing, steady, well lit, and mouth not covered works best.
- Video cutaways use your real product photos by default. AI scene shots keep the label from your photo, but check them before rendering, because small print can still come out wrong. Delete a bad one, or switch that line to a real photo.
- Videos are capped at 45s (`CG_MAX_VIDEO_SECONDS`).

## Use it honestly

Only clone your own face and voice, or someone who has agreed. Generated presenters are made-up people: don't prompt for a real person's likeness, and don't present an AI presenter as a real customer. TikTok, Instagram and YouTube require AI-generated or altered content to be labelled. Turn on their AI label when you post. The script writer is told not to invent claims, stats or fake "I've used this for years" testimonials. Keep it that way, because ad rules in most countries treat those as deceptive.
