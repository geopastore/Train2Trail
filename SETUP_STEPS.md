# Train2Trail: setup steps

A checklist to get the app online and continue work in a new Claude session.
Tick the boxes as you go.

---

## Step 1: Put the code on GitHub

Repo: https://github.com/geopastore/Train2Trail

- [ ] Unzip `Train2Trail.zip` on your computer.
- [ ] Open the repo page, then click **Add file → Upload files**.
- [ ] Open the unzipped `Train2Trail` folder and drag **everything inside it**
      into the upload area (not the folder itself).
- [ ] Check that these are in the list before committing:
  - `app.py`, `requirements.txt`, `README.md`, `CLAUDE.md`, `SETUP_STEPS.md`
  - folders `t2t/`, `data/`, `assets/`, `scripts/`, `tests/`, `legacy/`
  - `.streamlit/` and `.gitignore`. Windows and macOS sometimes hide files
    whose names start with a dot. If they are missing, see "Hidden files" below.
- [ ] Click **Commit changes**.

**Hidden files.** If `.streamlit/config.toml` didn't upload, create it on GitHub
instead: **Add file → Create new file**, type the name `.streamlit/config.toml`
(the `/` creates the folder), and paste:

```toml
[theme]
primaryColor = "#fe7600"
textColor = "#0b2545"

[server]
maxUploadSize = 50
```

> ⚠️ **Never put your OpenRouteService key in any file in the repo.** The repo is
> public, so anyone could use up your quota. The key only goes in Streamlit's
> secrets (Step 3).

---

## Step 2: Deploy on Streamlit Community Cloud (free)

- [ ] Go to https://share.streamlit.io and **sign in with GitHub**
      (the `geopastore` account).
- [ ] Click **Create app → Deploy a public app from GitHub**.
- [ ] Repository `geopastore/Train2Trail`, branch `main`, main file `app.py`.
- [ ] Optional: under **App URL**, pick a name, e.g. `train2trail.streamlit.app`.
- [ ] Click **Deploy**. The first build takes 2–5 minutes.

---

## Step 3: Add the OpenRouteService key (private)

- [ ] On share.streamlit.io, open your app's **⋮ menu → Settings → Secrets**.
- [ ] Paste this line with your real key between the quotes, then **Save**:

```toml
ORS_API_KEY = "paste-your-key-here"
```

- [ ] The app restarts by itself and now uses OpenRouteService for everyone.

Your key comes from https://account.heigit.org (log in → API Keys). Free daily
quotas: Matrix 500, Directions 2000, Elevation 2000. That's roughly 100–250
searches a day. Results are shared between visitors for 24 h, and when the
quota runs out the app switches to Valhalla by itself.

**Valhalla needs no sign-up and no key.** It is always there as the fallback,
and users can also choose "Valhalla only" in the sidebar.

---

## Step 4: Test the live app

Use real GPX files. Good tests:

- [ ] A **GB** trail, e.g. a stage of the Thames Path, Cotswold Way or South
      Downs Way.
- [ ] An **Italian** route, e.g. a stage of the Via Francigena or the Sentiero
      Italia CAI.
- [ ] A **loop** route (start = finish).
- [ ] A **GPX without elevation** (e.g. a route drawn in a planner): ascent
      should still appear, with the note "looked up from a terrain model".

For each one, check:

- [ ] The **map tiles** show (OpenTopoMap). Zooming in past level 17 should
      look enlarged, not blank.
- [ ] Under the station count, the caption says **"Station access measured
      along roads and paths with OpenRouteService"** (or Valhalla).
- [ ] Ticking a row shows **dashed access legs that follow roads and paths**.
- [ ] The **downloaded GPX** opens correctly in your watch app, Komoot,
      Strava or gpx.studio.

Write down anything odd (wrong station, strange access leg, error message).
Screenshots help.

---

## Step 5: Continue with Claude in the other account

- [ ] Start a new **Claude Code** session (claude.ai/code) with the repo
      `geopastore/Train2Trail` selected.
- [ ] First message, for example:

> Read CLAUDE.md and SETUP_STEPS.md. The app is deployed at
> <your app URL>. Here is what I found when testing: <your notes>.
> Let's fix these, then push the changes.

Claude reads `CLAUDE.md` automatically. It has every design decision made so
far, so you don't need to explain the history.

---

## Later: updating the app

Every push to the `main` branch on GitHub redeploys the app automatically
within a minute or two. No other steps are needed.
