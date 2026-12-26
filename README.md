# Stickboard

**[⬇ Download for Windows](https://github.com/ekarakus7/stickboard/releases/latest/download/Stickboard-Windows.zip)** (no Python needed; do not use "Code → Download ZIP", that is only the source code)

A daily / weekly / monthly sticky note board that lives on your Windows desktop.

- **Day, Week, Month and Done** views of the same notes
- **Important days** (holidays, birthdays, anniversaries, ...) in colour categories you can
  rename, recolour and hide; shown as banners and listed with a countdown in the **Dates** view
- One-click Turkish public holidays
- Drag notes between days; tear single rows off a monthly to-do note
- A torn row keeps the title of the note it came from
- Comment lines next to each note on the day page
- A larger board shows more; ready-made **board sizes** and four **text sizes** in the menu

## Install (Windows 10/11)

You do not need Python.

1. Download `Stickboard-Windows.zip` from the [latest release](../../releases/latest).
2. Right-click the zip and choose **Extract All**.
3. Double-click `install.bat` in the extracted folder.

The program is not code-signed, so Windows may say "Windows protected your PC".
Choose **More info → Run anyway**.

After installing, it starts with Windows (you can turn this off in the menu).
To update, download the new zip and run `install.bat` again.

## Where are my notes?

Only on your computer, in `%APPDATA%\Stickboard\notes.json`.
The program sends nothing over the internet.

## Run from source

    pip install -r requirements.txt
    pythonw stickboard.pyw
