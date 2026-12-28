#!/usr/bin/env python3
"""Illustrated narrated Kingdom onboarding video for the published v1.2.6 desktop release.

Reproducible from tracked source. Does not claim live UI footage or launch
Kingdom, install executables, read credentials, or make network requests.
Requires ffmpeg with drawtext/libx264, ffprobe, DejaVu Sans fonts and espeak (for narration).
"""
import argparse
import shutil
import subprocess
import tempfile
from pathlib import Path

W, H = 1280, 720
BG = (12, 17, 29)
CARD = (31, 43, 62)
BLUE = (79, 159, 246)
INK = (244, 247, 251)
MUTED = (168, 184, 202)
RED = (228, 96, 107)
GREEN = (107, 215, 159)
BASE = "github.com/wests-cmd/kingdom"

SCENES = [
    ("OPEN GITHUB", "Install Kingdom without coding", "Start on the repository README",
     ["github.com/wests-cmd/kingdom",
      "Click Releases or an installer link in the README",
      "Do NOT click Code > Download ZIP: that is source code"],
     "Open github dot com slash wests dash c m d slash kingdom. You do not need to write code or open a terminal. Click Releases, or scroll to the install links in the Read Me. Avoid Code Download ZIP: that is the source, not the desktop installer."),
    ("CHOOSE YOUR SYSTEM", "Pick ONE matching installer", "Published release v1.2.6",
     ["Windows x64: Kingdom-Setup-1.2.6.exe",
      "Intel Mac: Kingdom-1.2.6.dmg",
      "Linux x64: Kingdom-1.2.6.AppImage",
      "Debian or Ubuntu x64: kingdom-desktop_1.2.6_amd64.deb"],
     "Choose one installer for your computer. Windows uses the Setup E X E. Intel Mac uses the D M G. Linux uses the AppImage; Debian and Ubuntu users can use the D E B. These published packages include Kingdom's local runtime."),
    ("RELEASES / ASSETS", "Download from the release", "Select v1.2.6 > Assets",
     ["Open Releases and find v1.2.6",
      "Under Assets, click the matching installer",
      "Use SHA256SUMS to check your download if needed"],
     "If you opened Releases, select version one point two point six and find Assets. Download only the matching installer. SHA two five six sums provides checksums if you want to verify the file."),
    ("INSTALL ON DESKTOP", "Open the downloaded package", "No Python, Node or Docker setup",
     ["Windows: run Setup and follow the installer",
      "Intel Mac: open the DMG and install the app",
      "Linux: open AppImage, or install the DEB package",
      "Packages are unsigned; respect OS security warnings"],
     "Open your downloaded package and follow the normal system instructions. This desktop release does not require a separate Python, Node, or Docker installation. Windows and Mac packages are unsigned, and Mac is not notarized. Respect your computer's security controls; do not disable them to continue."),
    ("FIRST LAUNCH", "Open the Kingdom desktop app", "Complete the guided setup",
     ["Choose a profile suited to your computer",
      "Kingdom opens in its own desktop window",
      "Local opening passcode starts disabled",
      "Keep the owner access code private"],
     "Launch Kingdom from your applications. Follow the setup wizard and choose a profile that matches your computer. Kingdom opens in its own desktop window. The optional local opening passcode starts off. Keep the private owner access code secret."),
    ("FIRST TASK / NO MODEL", "Start with built-in analysis", "You can test Kingdom before adding AI",
     ["Open Runtime and select Start Runtime",
      "If Runtime is hidden, use advanced view in Settings",
      "Open Tasks and select Analyze text",
      "Paste a short paragraph and submit"],
     "You can test the basic built-in tools without downloading a model. Open Runtime and choose Start Runtime. If you cannot find it, choose the advanced view in Settings. Then open Tasks, select Analyze text, paste a short paragraph, and submit."),
    ("VERIFY RESULT", "Check the task actually completed", "Status, output and verification",
     ["Completed: inspect the output and verification",
      "Queued means the task has not finished",
      "Waiting approval means you must review it",
      "Starting Runtime never grants extra permissions"],
     "Wait for the task record to say completed, then inspect the actual output and verification. Queued is not finished. Waiting approval means you need to review the request. Starting the Runtime does not grant computer permissions."),
    ("OPTIONAL AI", "Want model-generated answers?", "Configure Routing after the first test",
     ["Open Routing and select a supported provider",
      "Save and test the model connection",
      "An unavailable provider cannot generate answers"],
     "To use model-generated answers, open Routing, select a supported configured provider, and test the connection. This is optional for the first built-in analysis task. A saved model name is not evidence that a model is actually running."),
    ("OPTIONAL COMPUTERS", "Connect another Knight safely", "Pairing is separate from tool approval",
     ["Nodes & Cluster: create a one-use invitation",
      "Check the computer identity and fingerprint",
      "Approve only the capabilities it needs"],
     "To add a computer, open Nodes and Cluster. Create a single use invitation. Check the device identity and fingerprint, then approve only the capabilities it needs. A connected device is not automatically trusted to run sensitive tools."),
    ("UPDATES AND HELP", "You are ready to use Kingdom", "Keep releases and permissions current",
     ["Windows: Settings > Desktop updates",
      "Intel Mac and Linux: use the matching new package",
      "Help: README, documentation and GitHub Issues",
      "This is an illustrated guide, not live screen capture"],
     "For later updates, Windows offers desktop updates in Settings, while Mac and Linux use new published packages. For help, check the Read Me, documentation or GitHub Issues. This video is an illustrated walkthrough, not a recording of the live application.")
]

def hex_color(value):
    return ''.join(f'{channel:02x}' for channel in value)


def add_box(filters, x, y, width, height, fill, border=None, radius=16):
    # Draw a filled panel and optional outline. Radius is retained in the
    # The parameter is retained for stable scene-builder calls; ffmpeg drawbox is square.
    filters.append(
        f'drawbox=x={x}:y={y}:w={width}:h={height}:color=0x{hex_color(fill)}:t=fill'
    )
    if border is not None:
        filters.append(
            f'drawbox=x={x}:y={y}:w={width}:h={height}:color=0x{hex_color(border)}:t=2'
        )


def add_text(filters, text_paths, work, value, x, y, size=24, color=INK, bold=False):
    text_path = work / f'text-{len(text_paths):03d}.txt'
    text_path.write_text(str(value), encoding='utf-8')
    text_paths.append(text_path)
    font_path = (
        '/usr/share/fonts/truetype/dejavu/DejaVuSans-Bold.ttf'
        if bold else '/usr/share/fonts/truetype/dejavu/DejaVuSans.ttf'
    )
    filters.append(
        f'drawtext=fontfile={font_path}:textfile={text_path}:expansion=none:'
        f'fontcolor=0x{hex_color(color)}:fontsize={size}:x={x}:y={y}'
    )


def slide_filters(index, scene, work, text_paths):
    category, title, subtitle, items, speech = scene
    filters = []
    add_box(filters, 0, 0, W, 9, RED)
    add_text(filters, text_paths, work, 'KINGDOM   /   GETTING STARTED', 70, 36, 19, BLUE, True)
    add_text(filters, text_paths, work, title, 70, 88, 44, INK, True)
    add_text(filters, text_paths, work, subtitle, 72, 149, 21, MUTED)

    add_box(filters, 69, 194, 1142, 410, (17, 24, 37), (79, 94, 117), 20)
    add_box(filters, 69, 194, 1142, 52, (42, 53, 70), None, 20)
    add_text(filters, text_paths, work, '●', 96, 205, 15, RED, True)
    add_text(filters, text_paths, work, '●', 121, 205, 15, (236, 184, 91), True)
    add_text(filters, text_paths, work, '●', 146, 205, 15, GREEN, True)
    add_box(filters, 197, 204, 930, 31, (18, 25, 38), (78, 93, 115), 9)
    address = 'https://' + BASE if index <= 2 or index == len(SCENES) - 1 else 'Kingdom native desktop app'
    add_text(filters, text_paths, work, address, 219, 208, 18, MUTED)
    add_text(filters, text_paths, work, category, 101, 268, 19, BLUE, True)

    spacing = 61 if len(items) == 4 else 76
    for number, item in enumerate(items):
        y = 318 + number * spacing
        fill = (41, 62, 86) if number == 0 else CARD
        border = BLUE if number == 0 else (65, 82, 107)
        add_box(filters, 111, y, 1044, 53, fill, border, 11)
        add_text(filters, text_paths, work, item, 136, y + 13, 21,
                 INK if number == 0 else MUTED, number == 0)

    add_box(filters, 50, 620, 1180, 56, (25, 35, 50), (63, 78, 96), 10)
    add_text(filters, text_paths, work,
             'Illustrated walkthrough • published v1.2.6 • not live footage',
             77, 633, 17, MUTED)
    add_text(filters, text_paths, work,
             f'{index + 1:02d} / {len(SCENES):02d}', 1060, 633, 18, BLUE, True)
    add_box(filters, 0, 701, W, 19, (31, 44, 63))
    add_box(filters, 0, 701, W * (index + 1) // len(SCENES), 19, BLUE)
    return filters


def cmd(args):
    try:
        subprocess.run(args, check=True, stdout=subprocess.DEVNULL, stderr=subprocess.PIPE)
    except subprocess.CalledProcessError as error:
        # CI should expose the actual encoder/filter failure instead of a
        # traceback with only the exit code.
        print(error.stderr.decode("utf-8", errors="replace")[-6000:])
        raise

def clip_length(path):
    return float(subprocess.check_output(
        ["ffprobe", "-v", "error", "-show_entries", "format=duration",
         "-of", "default=noprint_wrappers=1:nokey=1", str(path)], text=True).strip())

def create(out):
    missing = [name for name in ('ffmpeg', 'ffprobe', 'espeak') if not shutil.which(name)]
    if missing:
        raise RuntimeError('Required video tools are missing: ' + ', '.join(missing))
    out.mkdir(parents=True, exist_ok=True)
    with tempfile.TemporaryDirectory(prefix='kingdom-guide-') as dirname:
        work = Path(dirname)
        videos, preview_frames, text_paths = [], [], []
        for index, scene in enumerate(SCENES):
            frame = work / f'frame-{index:02d}.png'
            filters = slide_filters(index, scene, work, text_paths)
            cmd([
                'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
                '-f', 'lavfi', '-i', f'color=c=0x{hex_color(BG)}:s={W}x{H}:r=1',
                '-vf', ','.join(filters), '-frames:v', '1', str(frame)
            ])
            if index in (0, 1, 2, 4):
                preview_frames.append(frame)

            voice = work / f'narration-{index:02d}.wav'
            cmd(['espeak', '-v', 'en-us', '-s', '155', '-a', '155',
                 '-w', str(voice), scene[4]])
            seconds = clip_length(voice) + 0.5
            segment = work / f'segment-{index:02d}.mp4'
            cmd([
                'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
                '-loop', '1', '-framerate', '24', '-i', str(frame), '-i', str(voice),
                '-t', f'{seconds:.3f}', '-vf',
                f'fade=t=in:st=0:d=0.2,fade=t=out:st={seconds - 0.25:.3f}:d=0.25,format=yuv420p',
                '-c:v', 'libx264', '-preset', 'veryfast', '-crf', '27',
                '-r', '24', '-pix_fmt', 'yuv420p', '-c:a', 'aac', '-b:a', '96k',
                str(segment)
            ])
            videos.append(segment)

        concat_file = work / 'concat.txt'
        concat_file.write_text(
            ''.join("file '" + str(path) + "'\n" for path in videos),
            encoding='utf-8'
        )
        cmd([
            'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
            '-f', 'concat', '-safe', '0', '-i', str(concat_file),
            '-c', 'copy', '-movflags', '+faststart',
            str(out / 'kingdom-getting-started.mp4')
        ])

        preview_file = work / 'preview.txt'
        preview_file.write_text(
            ''.join("file '" + str(path) + "'\nduration 1.3\n" for path in preview_frames)
            + "file '" + str(preview_frames[-1]) + "'\n",
            encoding='utf-8'
        )
        cmd([
            'ffmpeg', '-y', '-hide_banner', '-loglevel', 'error',
            '-f', 'concat', '-safe', '0', '-i', str(preview_file),
            '-filter_complex',
            '[0:v]fps=1,scale=800:450:flags=lanczos,split[s0][s1];'
            '[s0]palettegen=max_colors=48[p];[s1][p]paletteuse=dither=bayer[v]',
            '-map', '[v]', '-loop', '0',
            str(out / 'kingdom-getting-started-preview.gif')
        ])
        for file in sorted(out.iterdir()):
            print(f'{file}: {file.stat().st_size} bytes')


if __name__ == "__main__":
    parser = argparse.ArgumentParser()
    parser.add_argument("--output-dir", type=Path, default=Path("docs/media"))
    create(parser.parse_args().output_dir)
