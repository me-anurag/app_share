# AppShare: setup on a new laptop (Windows)

## 1. Install once
- **Python 3.11 or newer** from python.org. During install, tick **"Add python.exe to PATH"**.
- **Google Chrome**. You need it for the UI tests and to make PDFs.

## 2. Unzip and install the packages
Unzip the project, for example to `D:\AppShare`. Open a terminal **in that folder** and run:

```
pip install -r requirements.txt
pip install httpx playwright
```

## 3. Start it
Double-click **`Start Control Center.bat`** (or run `python -m launcher`).
- The Control Center opens in the browser. Press **Start** to turn the server on.
- Open the phone app on the laptop at **http://127.0.0.1:8000**.
- Sign in with any sample account. The sign-in page lists them, e.g. `dr.mehta@riverside.edu` (teacher) or `kabir@riverside.edu` (student). Sign-in has no password.
- The first start creates the demo data (Riverside University) by itself in a `data\` folder.

## 4. The AI key (needed only for the agents)
Without a key everything works except building apps with AI and the Assistant.
- To turn them on, create a file named **`.env`** in the project folder containing:
  ```
  APPSHARE_MODE=university
  ANTHROPIC_API_KEY=<your key>
  ```
  You can also add the key in the Control Center under **Connect phones → Agent API key**.
- Ask your teammate for the key **privately**. Never commit `.env` or send it in a group chat.
- Every AI call costs money. Use the free test modes below for practice.

## 5. Check that everything works (free, no key needed)
```
python -m tests.run_all
```
You should see **ALL SUITES PASSED** with 23 suites (552 checks).

To run the evaluations for free (this replays recorded runs):
```
python -m evals.run --mode fake
```

## 6. Phones
The phone and the laptop must be on the same Wi-Fi, or the phone joins the laptop's hotspot. In the Control Center, open **Connect phones** and scan the QR code. To *install* the app on a phone you need an https address. The README section "Installing on phones" explains this.

## 7. Before you change anything
- Read **`docs/TEAM_SPLIT.pdf`** to see which files are yours.
- After editing anything in `frontend/`, increase the version in **both** `frontend/sw.js` and `APP_VERSION` in `frontend/common.js`, so phones pick up the change.
- Run `python -m tests.run_all` before sharing your changes.

## Problems
| Problem | Fix |
|---|---|
| `python` is not recognised | Reinstall Python with "Add to PATH" ticked, then open a new terminal |
| Port 8000 already in use | Close the other AppShare/server window, or restart the laptop |
| The page looks old after a change | Bump the version (section 7) and reload twice |
| `test_ui_smoke` says SKIPPED | Install Chrome and run `pip install playwright` |
