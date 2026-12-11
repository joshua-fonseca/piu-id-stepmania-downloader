<a id="readme-top"></a>

# PIUDSM Download Manager

A terminal program that downloads the fan-made StepMania packs for Pump It Up ID from the [Pump It Up ID StepMania blog](https://pumpitupidstepmania.blogspot.com/) and keeps your songs in one folder.

<details>
  <summary>Table of contents</summary>
  <ol>
    <li><a href="#about-the-project">About the project</a></li>
    <li><a href="#getting-started">Getting started</a></li>
    <li><a href="#usage">Usage</a></li>
    <li><a href="#roadmap">Roadmap</a></li>
    <li><a href="#acknowledgments">Acknowledgments</a></li>
  </ol>
</details>

## About the project

The blog posts a new pack every few months. Each pack is a large archive on MEGA or Google Drive, and some of the older links no longer work. This program reads the blog, shows every pack from V.3.1.0 onward in a list, and downloads and unpacks the ones you pick.

What it does:

* Checks the blog on every launch and tags packs that appeared since the last time.
* Checks each download link and shows whether it still works and how large the file is.
* Downloads one pack from MEGA and one from Google Drive at the same time. You can pause, resume or stop each one.
* Puts every song in a single folder. If a song is in more than one pack, the newest copy keeps its name and the older copy goes to `outdated_songs`, which is always the `organized` folder next to the program, wherever your songs folder is.
* Works out which packs you already have by looking at the songs in your folder, so it also works if you downloaded your songs some other way.
* Never overwrites a song folder you already have. Re-downloading a pack only adds files that are missing.

It downloads the NO BGA version of each pack.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

### Built with

* Python 3
* [gdown](https://github.com/wkentaro/gdown) for Google Drive
* [mega.py](https://github.com/odwyersoftware/mega.py) for MEGA
* WinRAR's `UnRAR.exe` for unpacking

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Getting started

The program only runs on Windows.

### Prerequisites

* Python 3, from [python.org](https://www.python.org/downloads/). Tick "Add python.exe to PATH" during setup.
* [WinRAR](https://www.win-rar.com/download.html). The program shows a red note at the top if it cannot find `UnRAR.exe`, and it will not start a download until WinRAR is installed.

### Installation

With the install script. Open PowerShell and run:

```powershell
irm https://raw.githubusercontent.com/joshua-fonseca/piu-id-stepmania-downloader/main/install.ps1 | iex
```

The script checks for Python, asks whether to install in the folder you ran it from (recommended: your StepMania `Songs` folder) or in another folder you type, downloads the program there, installs the Python packages and offers to start the program. If you would rather read it first, download `install.ps1`, open it in a text editor, then run it.

By hand:

1. Clone the repo
   ```powershell
   git clone https://github.com/joshua-fonseca/piu-id-stepmania-downloader.git
   cd piu-id-stepmania-downloader
   ```
2. Install the packages
   ```powershell
   pip install gdown mega.py==1.0.8 tenacity==5.1.5
   ```
   The `tenacity` version matters. Newer versions break MEGA downloads.
3. Start the program
   ```powershell
   python piu_manager.py
   ```

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Usage

The first time you run it, the program asks for your songs folder:

```
Ensure your PIU ID SM songs are all in one folder.
Paste the PATH of your PIU ID SM folder:
```

* If you already have songs, paste the path to the folder that holds them, for example `C:\StepMania\Songs\Pump It Up ID`. The songs must all be directly inside that folder, not in `V.3.6.0`-style subfolders. The program scans the folder once and marks the packs you already have.
* If you have no songs yet, press Enter. The program makes its own folder next to the scripts.

You can change the folder later under EDITABLE SETTINGS.

Keys:

| Key | What it does |
| --- | --- |
| Up / Down | Move the selection |
| Enter | Start a download, pause or resume a running one, or edit the selected setting |
| Shift+Enter | Stop a download completely. Enter then restarts it from the beginning |
| Q | Quit. It waits if a pack is being unpacked |

Settings:

* RAR output: where the downloaded archives are kept.
* PIUIDSM Pack Folder: your songs folder.
* Hide removed links: hides packs whose link no longer works. Off by default.
* Packs shown: how many rows the list shows at once (5, 10 or 20). The window needs to be tall enough for 20.

Start the program with `python piu_manager.py --auto` to queue every pack that is not downloaded and start them without pressing Enter.

A green row is a pack whose songs are on your disk. A red row is a link that was removed or is private, or a download that failed. V.3.1.0 and V.3.2.0 are in the list but their MEGA links are gone.

How it decides a pack is downloaded: it compares your folder names with the song lists in `songs_index.json`. For packs without an exact list yet, it falls back to the song titles on the blog post. A pack counts as downloaded if at least one of its songs is in your folder. A song that appears in several packs counts for the newest one.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Roadmap

- [x] Download from MEGA and Google Drive
- [x] Detect packs already on disk
- [x] Keep older copies of repeated songs in `outdated_songs`
- [ ] Exact song lists in `songs_index.json` for every pack. Six of seventeen are done.
- [ ] A "downloaded, N songs missing" status for packs you only partly have
- [ ] A choice between NO BGA and BGA downloads

Versions below V.3.1.0 are not included. Their links on the blog have been taken down.

<p align="right">(<a href="#readme-top">back to top</a>)</p>

## Acknowledgments

* The charts are made by the community and posted on the [Pump It Up ID StepMania blog](https://pumpitupidstepmania.blogspot.com/). This program only links to what is posted there.
* [Best-README-Template](https://github.com/othneildrew/Best-README-Template)

<p align="right">(<a href="#readme-top">back to top</a>)</p>
