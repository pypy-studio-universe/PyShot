# Share captures with Google Drive

PyShot can upload a capture to your own Google Drive and put its link on your clipboard. You sign in with Google
once, and until you do, PyShot uploads nothing.

## 1. Get a Google client file

Google needs to know which app is asking for access. PyShot is open source and has no shared key, so you create
your own. It's free.

1. Open Google's [personal setup page](https://console.cloud.google.com/auth/overview/personal) and sign in with
   the Google account whose Drive you want to use.
2. Create a new project, or keep the one it suggests.
3. For **Application type**, choose **Desktop app**.
4. Accept the terms and click **Continue**.
5. Click **Download JSON**. Google offers this file only once, so download it before you close the window.
6. [Turn on the Google Drive API](https://console.cloud.google.com/apis/library/drive.googleapis.com): check that
   the same project is selected at the top, then click **Enable**.

A personal client works only for the Google account that created it.

## 2. Sign in

1. Open **Preferences → Cloud** and set **Upload to** to **Google Drive**.
2. Click **Choose Client File…** and pick the JSON file you downloaded.
3. Click **Sign In with Google…** and allow access in your browser.

PyShot copies what it needs into the macOS Keychain, so you can delete the JSON file afterwards. Don't share it or
commit it to a repository.

## 3. Share

Click the cloud on a capture. PyShot uploads it and copies the link. If you aren't signed in, it asks you to sign in
first and then goes on with the upload.

| Capture | Folder in your Drive |
|---|---|
| Images | `py-shot/screenshot/images` |
| Videos and GIFs | `py-shot/screenshot/videos` |

You can rename or move these folders in Drive. PyShot still finds them.

**Anyone who has the link can view the capture.** To keep uploads private, set **Who can open links** to **Only me**.

To stop an upload, point at the card and click ✕.

### Make uploads smaller

In **Preferences → Cloud**, set **Optimize images** and **Optimize videos**. Only the uploaded copy changes. The
capture on your Mac stays as it is, and if optimizing doesn't make a file smaller, PyShot sends the original.

| Setting | Images | Videos |
|---|---|---|
| Off | The original file | The original file |
| Same quality, smaller file | Lossless WebP: every pixel stays the same | H.264 at high quality, same size |
| Smallest file | WebP, at most 1920 pixels wide | H.264, long side at most 1920 pixels, 30 fps |

Optimizing videos needs ffmpeg. GIFs follow the video setting, with fewer colors and frames. An image with a
VoiceOver description keeps its format, because WebP would lose the description.

## Manage what you shared

Choose **Google Drive Uploads…** in the PyShot menu.

| Action | What happens |
|---|---|
| Copy Link | Copies the link again |
| Edit | Opens the image in Markup. **Done** replaces it in Drive, and the link stays the same |
| Rename… | Changes the file's name in Drive |
| Turn Link Off / On | Right-click a capture. Off means only you can open it |
| Delete… | Turns the link off, then moves the file to your Drive's trash |

Videos and GIFs can be renamed, shared and deleted, but not edited. Drive keeps older versions of an edited image
for a while. Other people can't see them with a view link, but you can remove them in Drive.

## Privacy

- PyShot asks for one permission, `drive.file`. It can reach files it uploaded, and nothing else in your Drive.
- Your sign-in is stored in the macOS Keychain, not in PyShot's settings file.
- PyShot talks to Google directly. No other server is involved.
- **Sign Out** cancels PyShot's access at Google. Your files stay in Drive and their links keep working. Other
  Macs that use the same client file are signed out too.

## If something goes wrong

| Problem | What to do |
|---|---|
| "Your Google Drive is full" | Choose **Optimize and Try Again**, or **Manage Storage** to free up space. Gmail and Google Photos use the same storage |
| "You're offline" | Connect to the internet, then choose **Try Again** |
| "Waiting for network…" on a card | Nothing to do: the upload continues by itself if the network comes back within 2 minutes |
| "The connection is too weak" | Choose **Optimize and Try Again** for a smaller upload, or try again on a better network |
| "Your Mac has only … of storage left" | Free up space on your Mac. PyShot needs 500 MB to start a recording, and it stops and keeps the recording if space runs out |
| "The Google Drive API is turned off" | Do step 6 above, wait a minute, then try again |
| "Google does not accept this client file" | Create a new Desktop app client and choose its file |
| "Your Google sign-in has expired" | Sign in again. If it happens every week, your project is in Google's **Testing** mode: make a personal client as described above, or click **Publish app** on the project's [Audience page](https://console.developers.google.com/auth/audience) |
| `client_user_mismatch` in the browser | Sign in with the Google account that created the client |
| "The link is private" | Your company or school doesn't allow public links. The capture is uploaded, but only you can open it |
| "PyShot needs one more package" | In the PyShot folder, run `.venv/bin/pip install -r requirements.txt` |

## For a team

A personal client can't be shared. To let several people use one client, create a normal project with an
**External** audience (or **Internal** in a Google Workspace), add a **Desktop app** client, and click
**Publish app**. While a project is in **Testing**, only the test users you add can connect, and each sign-in
expires after 7 days.

To ship PyShot with the client already inside, save its JSON file as `pyshot/google_client.json`. People then only
need to click **Sign In with Google…**. They can still choose their own client file.
