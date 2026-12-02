# CaitlyGen guide (what the in-app assistant knows)

CaitlyGen is a personal studio for short UGC-style video ads (TikTok, Reels, Shorts). You give it yourself (a video or photo), your product photos and a rough idea; it writes a script you can edit, makes the voice and lip-sync, edits the video with captions, effects and music, and emails you when it's done.

## Pages
- **Studio** (/): start a new video. Ideas Umi sent from Umi AI wait at the top (**Umi sent you N new ideas**) until you open them.
- **Socials** (/socials): connect TikTok, Instagram and Facebook for posting.
- **Library** (/library): projects; each project page lists its videos with every version and scene.
- **Images** (/images): make presenter photos, product scenes, studio clean-ups; gallery.
- **Free library** (/stock, linked from Images, Studio and each video's Script tab): search free photos and videos.
- **Learning** (/learning): the playbook CaitlyGen learned from your edits and results.
- **Credit** (/wallet): balance, top-ups, spending history.
- **Feature intro**: the first time the app opens, a few slides you swipe through show what CaitlyGen does (Studio, script, Edit & Director, render, Library, Images & research, learning, credit, the app). Watch it again any time: tap **?** in the top bar → **Watch the intro**, or [open the intro](/?intro=1). Its last slide offers **Start creating**, **Show me around** (the step-by-step tour) and installing the app.
- **What's new**: after an update, Umi shows what changed the next time you open Studio (a short tour that points at each new thing; a dot on **?** means there's something new). See it again any time: **?** → **What's new**. Newcomers get the feature intro instead.
- **Tour with Umi**: Umi, the little mascot, gives a step-by-step guided tour on the page itself. Tap **?** in the top bar → **Tour with Umi** any time. Link: [Start the tour](/?tour=1).
- **Apprentice** (/apprentice, linked from Learning): a free model (a small one on the server, or a free hosted one on OpenRouter when APPRENTICE_BACKEND=hosted, which needs no server memory and keeps to a daily free-request budget shown on the page) that learns the paid AI's text jobs (Director, learning, script drafts) and takes them over gradually (Watching → Trial → Trusted), plus a memory that reuses product research and repeated Director instructions for free. Voice, lip-sync, images and music stay with fal.ai. Saved money shows there and on the Credit page.

## Making a video, step by step
1. On Studio, tap **Add yourself**: a 10–60 second video of you talking to the camera (best: front-facing, good light, mouth visible, phone upright) or a photo. On phones, **Record yourself now** opens the front camera. No photo of yourself? Make a presenter in Images.
2. Add up to 6 **product photos** (tap +, or "From your gallery").
3. **The idea**: type it roughly, or tap **Record a voice note**, or both. Example: "30s ad for my shea butter, for dry skin, handmade, end with order on Instagram".
4. Options: **Project** (keeps videos organised), **Length** (15/30/45s), **Captions**, **Research it online** (searches the web for facts about the product, ~$0.20), **AI scene shots** (2 lifestyle images of your product, ~$0.08), **Render straight away** (skip reviewing the script), **Voice** (upload a voice sample if you used a photo).
5. Tap **Write the script** (~$0.10). You get an email when it's ready.
6. On the video page (on phones it has tabs: Video, Script, Edit, Director, Files):
   - **Script**: edit any line, choose the shot for each line (You or a product photo), reorder by dragging blocks on the timeline, add/remove lines. Under each line: transition in, hold (pause), sticker, sound effect.
   - **Edit**: caption style (Bold pop, Karaoke, Clean, Boxed, Off) and position, look (colour grade), pace, hook title, end card, punch-in zooms, flash cuts, progress bar, background (green/blue screen, AI cut-out) and music (library, generate a royalty-free track by mood, or upload your own).
   - **Director**: type plain instructions ("punchier hook, 20 seconds, karaoke captions, then render") and it changes the script and edit for you (~$0.03 each).
   - The bottom bar shows the length and the cost to render, or "free re-export" when only edit settings changed.
   - After **Write the script**, the page shows **✦ Script ready**: the video isn't made yet. The preview shows your clip or photo labelled "not rendered yet" (tap it to play your clip); **Check the script** takes you to the script.
7. Tap **Render video**. Progress shows Script → Voice → Lips → Edit → Ready. You can close the page; an email arrives when it's done. Once it's rendered you can still change anything and render again: edit-only changes (captions, look, music, stickers, backdrop) re-export free; changed words cost the voice and lips again.
   - **Umi Pop** while you wait: on the rendering screen tap **▶ Play Umi Pop while you wait** for a little match-3 game. Swap two neighbouring tiles to line up 3 of a kind (tap one then its neighbour, or swipe); 4 in a line clears the whole row or column, 5 clears every tile of that kind. No lives, no timer; your best score is kept on the device; ♪ turns the sound off. The top of the game shows how the render is going, and when the video is done a **Your video is ready → Watch it** bar appears. ✕ goes back to the video page any time.
8. **Download** it, then rate it (👍/👎 + note) and later add views/likes/sales so CaitlyGen learns what works.

## Costs (prepaid credit, no subscription)
- Script ~$0.10, research ~$0.20, voice ~$0.02 per 30s, lip-sync of your own video $0.20 flat up to 40s, photo animation ~$0.20 per second on camera, AI scene image ~$0.04, music track ~$0.03, AI cut-out ~$0.02 per second, director ~$0.03 per instruction, learning ~$0.04.
- A 30s video from your own video ≈ $0.35–0.55. From a photo ≈ $4.30 (animation is billed per second) — using a video of yourself is much cheaper and more real.
- Re-rendering with only edit changes (captions, look, music, stickers, backdrop) is free.
- Credit page has **two pots**, because fal.ai and Anthropic are prepaid separately: **fal.ai** pays for voice, lip-sync, photo animation, images, music and cut-outs; **Anthropic** pays for scripts, research, the Director and learning. Each pot has its own ring, **Set** (match the provider's dashboard) and **Add a top-up**. A pot showing "Not set" is counted but not guarded until you Set it. The top bar shows the pot closest to running out. Emails after every video (both pots) and when a pot drops below 50%, 25%, 10%. Nothing paid runs if its pot can't cover it; the other pot's work carries on. For most people fal.ai runs out first (lip-sync ~$0.20 a video), so it decides how many videos are left.
- **The chat (Umi)**: when an Anthropic key is set and the Anthropic pot has credit, Umi runs on Claude: it can look up your videos and drafts (including the plan you made with Umi in Umi AI), projects, playbook and credit, and can propose things to make, like a presenter for a draft. A proposal shows as a card with the prompt and its cost; nothing is made or charged until you tap **Make it**, and **Use for the draft** puts the new presenter on the draft. Each chat message costs a few cents from the Anthropic pot (shown as "Umi chat" on the Credit page). When that pot is empty, the free open-source model answers instead, and it can't look up your videos.
- You can keep typing while Umi answers: a message sent mid-answer shows as **Queued** and goes out by itself as soon as she finishes.

## Library
- Every render is kept as a version (v1, v2…): play, download, delete. Deleting the newest makes the previous one the main video.
- Scenes: each shot of the latest render as its own clip without captions/music, for re-editing in other apps. Download each, or the whole video + scenes as a ZIP. Project pages have "Download all (.zip)".
- Delete a version, scene, video (⋯ menu or bottom of the video page) or project (keep its videos or delete everything). Move videos between projects from the ⋯ menu.

## Images
- Presenter (a realistic made-up person), Product scene (your exact product in a setting; needs a product photo), Studio clean-up (needs a product photo), Anything.
- Best ~$0.04, Draft ~$0.003. In the gallery: ☺ use as presenter, ▣ add as product, ✦ put the product in a new scene, ✕ delete. Then "New video with these".

## Free library (free photos and videos)
- Search millions of free photos and videos from **Pexels**, **Pixabay** and **Openverse** inside the app: open **Images → Free photos & videos**, or tap **Free library** next to Products on Studio, or **+ Free photo or video** under the lines on a video's Script tab. Choose Photos or Videos, a site (or all), and **Upright only** for 9:16 shots; the idea chips are quick starts.
- If **Suggested for you** shows a message instead of pictures, it says why (for example a site needs a key, or is busy); **Open the free library** still works.
- Studio suggests free shots by itself, matched to your idea once you type it (for example "my shea butter for women with dry skin" shows women applying cream, and shea butter / skincare jars):
  - **People ideas** (under **Free photos & videos**): tap one to use it as a cutaway between your lines, or **Make a presenter like this**: Umi describes the look (clothes, hair, setting, never the face, about $0.01), you can edit the description, then **Make my presenter** creates a made-up person in that style (about $0.04) and puts them straight into **Add yourself**, ready to speak your script. The real person in a stock shot is never made to speak your ad.
  - **Product ideas** (under Products): tap one to use it **as the product** (handy for testing) or as a cutaway.
  - ↻ shows different ones; **More →** (or the last tile) opens the full library on that theme.
- Every free photo or video, wherever it appears (search results, saved items, People ideas, Product ideas, the picker), offers the same three choices: **Use as the product**, **Use as a cutaway** (between your lines, or as the background behind you), and **Make a presenter like this** (a made-up person in that look, put into **Add yourself**; not offered from a video's Script tab, which already has its presenter). Videos can be the product too.
- Tap a result to preview it, then:
  - **Use as the product** (photos): the video cuts to it as your product. Handy for testing before you have your own photos.
  - **Use as a cutaway** / **Use in my video**: a shot between your lines (videos play, muted under your voice). On a video's Script tab it appears as one more shot button on every line (▶ marks a video); tap it on the lines you want. It can also be the **background behind you**: Edit → Background → Green/Blue screen or AI cut-out → pick the photo or clip.
  - **Download** to keep it on your phone, or **add it to a video in progress**.
- Everything you use is saved under **Saved to your library** for next time (videos are kept as upright clips up to 30 seconds). Free, no credit used. A video takes about 20 seconds to fetch.
- Stock people are never used as the presenter (the person who speaks the ad): a real stranger would appear to recommend a product they never used, and the sites forbid it. The presenter is you, or a made-up person from Images → Presenter.
- Licences: Pexels, Pixabay and Unsplash need no credit (crediting Unsplash photographers is appreciated: the preview shows the line). Some Openverse and Wikimedia files (Creative Commons BY) ask for a credit line: the preview says so, and **Copy** puts it on your clipboard for your caption.
- Search covers **Pixabay** (photos and videos; free key PIXABAY_API_KEY), **Unsplash** (beautiful photos; free key UNSPLASH_ACCESS_KEY), **Openverse** (Creative Commons photos; no key), **Wikimedia Commons** (photos and videos; no key; more documentary-style) and Pexels (only with a PEXELS_API_KEY; Pexels has paused new keys). Keys go in the server's .env. Only licences that allow ads with no strings attached are shown (no share-alike or non-commercial). Wikimedia videos come as WebM, which iPhones can't play, so CaitlyGen converts them automatically: the preview is a short MP4 made on the spot (a few seconds the first time), and anything you save, use or download is an MP4.
- **More free sites** (in the library, under the search): buttons open Pexels, Pixabay, Mixkit, Coverr and Unsplash in a new tab (they can't be shown inside the app). Found something? Either **paste its link** (a Pexels or Pixabay page link works as is; for other sites long-press the video or photo and choose Copy video address / Copy image address), or tap **Download** on that site and then **Add from your phone**. Either way it lands in your library with the same options: product, cutaway, background.

## Learning
- After you approve an edited script or rate a video, CaitlyGen updates its playbook. New scripts use it plus your best-performing scripts. You can add your own rules (never changed by the app), edit or delete lessons, pause, or reset.

## Umi AI (your chat) and the studio
- Umi, in your Umi AI chat, can plan an ad with you and **send it here as a draft**: it shows in Recent and in its project with a **✦ From Umi** badge, and you get an email. Open it (the link in Umi's message, or tap the draft): the idea, length, project and product photos are filled in, and Umi's notes and reference links sit on top. **Add yourself**, check the rest, then tap **Write the script**. Umi can't spend money, write scripts, render or delete anything; you do those here.
- When the video is done, Umi can read it back (script, versions, poster, your rating and numbers) to add it to your portfolio and remember what worked. **Send to Umi** on a finished video opens your Umi AI chat about it (when it's set up).
- Umi can also **remove a photo's background or make it sharper and bigger** (2x or 4x) for your portfolio, free, on your server. It works one photo at a time and waits while a video is rendering, so it can take a minute. Results are kept 24 hours. Face restoration isn't available on this server.
- **Learning → Umi AI connection** shows whether Umi is connected and when it last connected, and has **Rotate the token** (the new token is shown once: put it in Umi AI's settings as CAITLYGEN_MCP_TOKEN).

## Socials (posting finished videos)
- **Socials** (/socials, also in the Library and on each finished video): connect **TikTok**, **Instagram** and **Facebook** once (each card has a "How to set up" list). WhatsApp, X and other apps use your phone's **Share** button, no setup.
- On a finished video, **Post it** (Video tab): tick platforms → **Write the posts** (Claude writes one per platform, about $0.03) → edit → **Send** (Instagram and Facebook post directly; TikTok goes to your **drafts**: open TikTok, tap the notification, paste the caption, switch on the AI-generated label, post) and **Share…** for WhatsApp/X (the video opens in your phone's share sheet and the caption is copied).
- Instagram needs a Professional (Business) account; Facebook posts go to a Page, not a personal profile; TikTok drafts can't carry a caption (that's TikTok's rule), so paste it.
- Posting problems show next to each platform in plain words; the usual fix is **Reconnect** on the Socials page.

## Phone (install as an app)
- Tap **Install** in the top bar (or [open the install guide](/?install=1)) and Umi shows the right steps for the device it detects.
- iPhone/iPad in Safari: tap Share (square with an arrow; on iPhone in the bottom bar, or tap ⋯ first), scroll, tap **Add to Home Screen**, then **Add**. In Chrome/Edge/Firefox on iOS: Share in the address bar or menu → Add to Home Screen (if it's missing, open the page in Safari).
- Android Chrome: tap **Install CaitlyGen** in Umi's guide (one tap), or ⋮ → Add to Home screen / Install app. Samsung Internet: ≡ → Add page to → Home screen. Firefox: ⋮ → Install.
- Computer: the install icon in the address bar (Chrome/Edge), or File → Add to Dock (Safari on Mac).
- Once installed it opens full screen and stays signed in. If a password is set, you sign in once per device on the sign-in page.

## Troubleshooting
- **Free library says a site needs a key, or refused the key**: get the free key (pexels.com/api, pixabay.com/api/docs), put it in the server's .env as PEXELS_API_KEY / PIXABAY_API_KEY, restart.
- **Tapping a link seems to do nothing**: a thin bar at the very top shows the page is loading; some pages (a video with many versions) take a few seconds.
- **"You're in a browser window, not the CaitlyGen app"**: on iPhone, links from other apps (like Umi AI) open in a browser window, not the installed app; that's an iPhone rule. Open **CaitlyGen** from the Home Screen instead: Umi's ideas wait on the Studio page.
- **Why did one video cost about $4?** It was made from a photo: animating a photo is billed per second (~$0.20/s, so ~$4 for 30s). A video of yourself is lip-synced for $0.20 flat up to 40s.
- **Opening screen**: when the app opens, Umi bounces while CaitlyGen checks the studio, video engine, editing tools, library, script writer, voice and credit, then fades into the app. It shows once per launch (add ?splash=1 to any page to see it again). A ✓ means ready, – means something still to set up (like a missing key), and ! means a part isn't running; then Umi looks worried, says what's wrong, and offers Continue anyway. Ask the person who installed CaitlyGen to restart it if the video engine or editing tools show !.
- **Guide chat says OpenRouter refused the key**: make a new free key at openrouter.ai/keys, put it in ASSISTANT_API_KEY in the server's .env, restart.
- **Guide chat mentions privacy settings**: on openrouter.ai, Settings → Privacy, allow free models, then ask again.
- **"would cost ~$X, but only $Y of fal.ai (or Anthropic) credit is left"**: top up on that provider, then record it on that pot on the Credit page (or Set it to the dashboard's amount).
- **Research was skipped**: web search may be disabled for the Anthropic organisation; an admin can enable it in the Anthropic Console. The script is still written from the brief.
- **A render failed with a model/field error**: the job page shows the provider's message; it usually means a provider changed its inputs — the person who installed CaitlyGen can fix one line in providers/fal.py. Try again after.
- **Lips look off**: use a front-facing, steady, well-lit clip with the mouth visible; avoid hands over the face.
- **Captions spelled oddly**: edit the line text; captions follow the script.
- **Green screen edges**: light the screen evenly and stand a step away from it; or use AI cut-out.
- **No email arrived**: check spam; email settings (SMTP) live in the server's .env.
- **Page looks old after an update**: close and reopen the tab (or the home-screen app).
- **Video too long**: the limit is 45s; shorten lines or ask the Director "make it 30 seconds".
