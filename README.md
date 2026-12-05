# Moiré

A small personal wallpaper library hosted on GitHub Pages. Wallpapers live in this repository, and the gallery is plain HTML, CSS, and JavaScript.

There is no build step, package manager, database, backend, external image host, or third-party service. The repository is the content source.

A GitHub Actions workflow keeps the wallpaper manifest in sync and deploys the site automatically whenever changes are pushed to `main`. Local Python and manual sync runs are optional.

## Public addresses

Once GitHub Pages is enabled:

- Gallery: <https://speyll.github.io/moire/>
- JSON manifest: <https://speyll.github.io/moire/data/wallpapers.json>
- Image base: <https://speyll.github.io/moire/images/wallpapers/>
- Video base: <https://speyll.github.io/moire/videos/wallpapers/>
- Still feeds: <https://speyll.github.io/moire/feeds/all.txt>, plus `landscape.txt`, `portrait.txt`, and `square.txt`
- Animated feeds: <https://speyll.github.io/moire/feeds/animated/all.txt>, plus `landscape.txt`, `portrait.txt`, and `square.txt`

The site is a GitHub Pages project site, so it lives under `/moire/`. Manifest paths and public links account for that prefix.

## Repository layout

```text
moire/
├── .github/
│   └── workflows/
│       └── sync-and-deploy.yml
├── index.html
├── .nojekyll
├── README.md
├── data/
│   └── wallpapers.json
├── images/
│   └── wallpapers/         # still images
├── videos/
│   └── wallpapers/         # animated videos
├── feeds/                  # generated at deploy time, not committed
│   ├── all.txt             # still-image feeds (stable existing URLs)
│   ├── landscape.txt
│   ├── portrait.txt
│   ├── square.txt
│   └── animated/           # video-only feeds
│       ├── all.txt
│       ├── landscape.txt
│       ├── portrait.txt
│       └── square.txt
├── scripts/
│   ├── generate_feeds.py
│   └── sync_wallpapers.py
└── assets/
    ├── css/
    │   └── style.css
    ├── js/
    │   └── app.js
    └── favicon.svg
```

- `images/wallpapers/` holds still image files.
- `videos/wallpapers/` holds animated wallpaper video files.
- `data/wallpapers.json` is the public manifest and the gallery's only content source.
- `scripts/sync_wallpapers.py` imports new media and refreshes dimensions/orientation.
- `scripts/generate_feeds.py` writes still-image and animated-video feeds from the manifest.
- `.nojekyll` tells GitHub Pages to publish files as-is.

## Add wallpapers

1. Add still images to `images/wallpapers/` or animated videos to `videos/wallpapers/`.
2. Commit and push the media to `main`.

The `Sync wallpapers and deploy` workflow then:

- Installs FFmpeg on the GitHub-hosted runner only when supported video files are present (FFmpeg supplies `ffprobe`).
- Runs `scripts/sync_wallpapers.py` on the runner.
- Adds new images and videos to `data/wallpapers.json`, preserving existing metadata and ordering.
- Commits the updated manifest with a `github-actions[bot]` identity if it changed.
- Generates the still-image feeds and `feeds/animated/*.txt` from the updated manifest.
- Deploys the updated site to GitHub Pages.

No local Python installation is required.

### Run the sync locally (optional)

The manual sync remains available for local development. Image-only collections need Python 3 and its standard library. If supported video files are present, local sync also needs `ffprobe` (provided by FFmpeg); the GitHub Actions runner installs it automatically.

```bash
python3 scripts/sync_wallpapers.py --dry-run
python3 scripts/sync_wallpapers.py
```

Review `data/wallpapers.json`, then commit and push the images and manifest. The workflow also runs the sync, so pushing only the images is sufficient.

### What the sync script does

- Scans `images/wallpapers/` and `videos/wallpapers/`, ignoring hidden files and `.gitkeep`.
- Supports JPG, JPEG, PNG, WebP, and AVIF still images.
- Supports MP4, M4V, WebM, and OGV video files.
- Adds each supported media file exactly once.
- Generates a default title from the filename.
- Reads real image dimensions and uses `ffprobe` for video stream dimensions, including 90°/270° display rotation metadata.
- Stores `width`, `height`, and `orientation` for both media types.
- Preserves existing titles, descriptions, IDs, manual order, and other metadata.
- Refreshes technical dimension fields when an existing image changes.
- Removes manifest entries automatically when their managed image or video file is deleted. It only prunes when the corresponding media directory exists, so an incomplete checkout does not erase entries.
- Keeps entries for files that still exist even if their metadata cannot currently be read, reporting a warning instead.
- Writes nothing when the manifest is already up to date.
- Supports `--dry-run` to preview without modifying the manifest.

The default title removes the extension, separators, resolution, and format tokens. For example, `quiet-dunes_1920x1080_png.avif` becomes `Quiet dunes`. Edit `title` in `data/wallpapers.json` if you want a different name.

## Manifest

`data/wallpapers.json` is a top-level array. A generated entry looks like this:

```json
{
  "id": "10b88b67-89f1-5b79-a6b6-8ad6ce4d0236",
  "title": "Quiet dunes",
  "image": "images/wallpapers/quiet-dunes_1920x1080_png.avif",
  "width": 1920,
  "height": 1080,
  "orientation": "landscape",
  "order": 10
}
```

A video entry uses `type: "video"` and a `video` path instead of `image`:

```json
{
  "id": "stable-id-derived-from-video-path",
  "title": "Slow clouds",
  "type": "video",
  "video": "videos/wallpapers/slow-clouds.mp4",
  "width": 1920,
  "height": 1080,
  "orientation": "landscape",
  "order": 20
}
```

| Field | Type | Notes |
| --- | --- | --- |
| `id` | string | Stable identifier derived from the media path. |
| `title` | string | Searchable display name. |
| `image` | string | Repository-relative path for a still image. |
| `type` | string | Set to `video` for animated entries; existing image entries may omit it. |
| `video` | string | Repository-relative video path for animated entries. |
| `width` | number | Display width in pixels. |
| `height` | number | Display height in pixels. |
| `orientation` | string | `portrait`, `landscape`, or `square`. |
| `order` | number | Lower numbers appear first in manual order. |
| `description` | string | Optional. Shown in the full-resolution preview. |

Orientation is calculated from the actual dimensions:

- Portrait: height is greater than width.
- Landscape: width is greater than height.
- Square: width and height are equal.

The gallery uses the stored dimensions for filtering, so it does not load every full-size image just to determine orientation.

### Edit, reorder, or remove entries

- Edit `title` or add an optional `description` directly in the manifest.
- Reorder by changing `order` values. Lower numbers appear first. Ties keep their order in the JSON file.
- To remove a wallpaper, delete its file from `images/wallpapers/` or `videos/wallpapers/` and push. The next GitHub Actions sync automatically removes its manifest entry, then regenerates the feeds and deploys the cleaned gallery.
- The sync only prunes entries when the corresponding media directory exists. If an entire directory is absent (for example, in an incomplete checkout), its entries are preserved.
- To rename a media file while preserving its title, description, ID and order, rename the file and update its `image` or `video` path in the manifest before pushing. Otherwise the old entry is removed and the renamed file is imported as a new entry.

## Feeds

Eight permanent plain-text feeds are generated on every deployment.

Still-image feeds (these existing URLs stay image-only):

- <https://speyll.github.io/moire/feeds/all.txt>
- <https://speyll.github.io/moire/feeds/landscape.txt>
- <https://speyll.github.io/moire/feeds/portrait.txt>
- <https://speyll.github.io/moire/feeds/square.txt>

Animated-video feeds:

- <https://speyll.github.io/moire/feeds/animated/all.txt>
- <https://speyll.github.io/moire/feeds/animated/landscape.txt>
- <https://speyll.github.io/moire/feeds/animated/portrait.txt>
- <https://speyll.github.io/moire/feeds/animated/square.txt>

Each feed contains one absolute direct media URL per line and nothing else. URLs keep the manifest's manual order. Static feeds never contain videos, so existing scripts that consume the image feeds remain compatible. Empty feeds are valid empty files.

Feeds come from `data/wallpapers.json`, never from scanning the media directories. They are generated during deployment and are not committed.

Generate them locally when needed:

```bash
python3 scripts/generate_feeds.py
```

## Gallery thumbnails

The gallery uses generated WebP previews instead of loading original media into every card. GitHub Actions creates thumbnails under `thumbnails/` during each deployment:

- Still images are resized to a maximum 640 px edge.
- Animated wallpapers get a representative frame as a WebP preview; the original video is only loaded in the full preview dialog.
- Card previews are lazy-loaded. The first few visible cards receive higher fetch priority.
- Full-resolution originals, copy actions, direct links and all eight feeds remain unchanged.
- `thumbnails/` is generated output and is not committed.

For local preview, generate the thumbnails once with FFmpeg installed:

```bash
python3 scripts/generate_thumbnails.py
```

Useful options: `--max-dimension 640`, `--quality 84`, `--seek 0.7` for the video frame, and `--force` to regenerate existing previews.

## Preview locally

The gallery fetches the manifest, so serve the site over HTTP instead of opening `index.html` with a `file://` URL.

From the repository root:

```bash
python3 -m http.server 8000
```

Then open <http://localhost:8000/>.

To reproduce the `/moire/` path used by GitHub Pages, serve the parent directory:

```bash
cd ..
python3 -m http.server 8000
```

Then open <http://localhost:8000/moire/>.

## GitHub Pages setup

The site is now deployed by GitHub Actions, not from a branch. Change the repository setting once:

1. Open the repository on GitHub.
2. Go to **Settings → Pages**.
3. Under **Build and deployment**, set **Source** to **GitHub Actions**.
4. Do not select **Deploy from a branch**.

After that, push to `main` or run **Sync wallpapers and deploy** from the **Actions** tab. The workflow publishes <https://speyll.github.io/moire/>.

If **Source** is left on **Deploy from a branch**, the `Deploy to GitHub Pages` job fails because `actions/deploy-pages` requires the GitHub Actions source.

### What the workflow does

- Triggers on pushes to `main` and on manual dispatch.
- Uses a GitHub-hosted Ubuntu runner with Python 3.12.
- Installs FFmpeg/`ffprobe` only when supported videos are present.
- Runs `scripts/sync_wallpapers.py` to synchronize still and animated media.
- Commits only `data/wallpapers.json` when it changes, using `github-actions[bot]` and a `[skip ci]` message.
- Generates all four still-image feeds and all four `feeds/animated/*.txt` feeds after the manifest is final.
- Uploads the repository root as the Pages artifact, including `.nojekyll` and the generated feeds, and deploys it with `actions/deploy-pages`.
- Uses a `github-pages` concurrency group with `cancel-in-progress: false`, so pushes are queued instead of racing.
- Grants only `contents: write` to the sync job and only `pages: write` plus `id-token: write` to the deploy job.
- Pushes the bot commit with the workflow's `GITHUB_TOKEN`. Such pushes do not start new workflow runs, and the workflow also skips bot or `[skip ci]` pushes as a safeguard.

The `/moire/` project-site prefix is unchanged. Image paths in the manifest remain repository-relative (`images/wallpapers/...`), and the gallery's existing URL resolver adds the correct base path.

## Gallery controls

- **Search** filters by title, ignoring accents and case.
- **All, Still, Animated** filter by media type; **All, Portrait, Landscape, Square** filter by dimensions stored in the manifest. The two filters combine (for example, Animated + Portrait).
- **Manual order** and **Title A–Z** change the display order.
- **Copy all** copies every still-image and video URL, one per line, in manual order.
- **Copy shown** copies the current filtered results in their current sort order.
- **Download list** saves all media URLs as `moire-wallpapers.txt`.
- **Manifest** opens the public JSON manifest.
- **Feeds** lists the four still-image feeds and four animated-video feeds. Each row has a copy button for the feed URL and a link that opens the feed itself.
- Clicking a still wallpaper opens its full-resolution preview; clicking an animated wallpaper opens a native video player. Use the arrow buttons or arrow keys to move, and Escape to close.
- Animated card previews are muted, looped, lazy-loaded near the viewport, and paused when scrolled away. Neither cards nor the preview autoplay when reduced motion is enabled.
- Each card has a copy button and an open-original link for its direct media URL.

A direct media URL looks like:

```text
https://speyll.github.io/moire/images/wallpapers/example.avif
https://speyll.github.io/moire/videos/wallpapers/example.mp4
```

## URL handling

`assets/js/app.js` has one same-site media URL resolver. The gallery, preview, per-card actions, bulk copy actions, and text export all use it.

The resolver:

1. Derives the site base from the current page, such as `/moire/`.
2. Accepts repository-relative paths and root-relative paths.
3. Rebases paths under the GitHub Pages project prefix.
4. Rejects external origins and paths outside the site.
5. Returns absolute URLs for links and exports.

For example, both `/images/wallpapers/example.avif` and `images/wallpapers/example.avif` resolve to `https://speyll.github.io/moire/images/wallpapers/example.avif`.

## Limits

- There are no generated thumbnails; still cards use original images and animated cards use the original video files. Optimised WebP/AVIF images and reasonably sized videos keep the gallery fast.
- MP4/H.264 is the recommended video format for broad browser compatibility. WebM and OGV playback depends on the browser's installed codecs.
- The gallery requires JavaScript.
- The sync script reads dimensions but does not edit pixels, transcode videos, convert formats, or create thumbnails.
- The manual order is numeric. Ties fall back to the entry order in the JSON file.
- If a media file is deleted but its manifest entry remains, the card shows an unavailable-media fallback. Remove the entry to clear it.
- Direct links are stable as long as the image path stays the same.
