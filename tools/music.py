import os
import platform
import shutil
import subprocess
import webbrowser
from typing import Optional

try:
    from ytmusicapi import YTMusic
except ImportError:
    YTMusic = None


_OAUTH_PATH = os.environ.get("YTMUSIC_OAUTH", "oauth.json")
_ytmusic: Optional["YTMusic"] = None


def _client() -> Optional["YTMusic"]:
    global _ytmusic
    if YTMusic is None:
        return None
    if _ytmusic is None and os.path.exists(_OAUTH_PATH):
        _ytmusic = YTMusic(_OAUTH_PATH)
    return _ytmusic


def _media_key(action: str) -> bool:
    """Send a media key to the OS. Returns True if dispatched."""
    system = platform.system()

    if system == "Darwin":
        keycode = {"play_pause": 49, "next": 124, "prev": 123}.get(action)
        if keycode is None:
            return False
        subprocess.run(
            ["osascript", "-e",
             f'tell application "System Events" to key code {keycode}'],
            check=False,
        )
        return True

    if system == "Windows":
        try:
            import ctypes
            VK = {"play_pause": 0xB3, "next": 0xB0, "prev": 0xB1}[action]
            KEYEVENTF_KEYUP = 0x0002
            ctypes.windll.user32.keybd_event(VK, 0, 0, 0)
            ctypes.windll.user32.keybd_event(VK, 0, KEYEVENTF_KEYUP, 0)
            return True
        except Exception:
            return False

    if system == "Linux":
        cmd = {"play_pause": "PlayPause", "next": "Next", "prev": "Previous"}.get(action)
        if cmd and shutil.which("playerctl"):
            subprocess.run(["playerctl", cmd.lower()], check=False)
            return True
        return False

    return False


async def handle_music(text: str) -> str:
    text_lower = text.lower()

    if "pause" in text_lower or ("stop" in text_lower and "music" in text_lower):
        return "Paused" if _media_key("play_pause") else "Media control unavailable"

    if "skip" in text_lower or "next" in text_lower:
        return "Skipping" if _media_key("next") else "Media control unavailable"

    if "previous" in text_lower or "back" in text_lower:
        return "Going back" if _media_key("prev") else "Media control unavailable"

    if "play" in text_lower:
        query = (
            text_lower
            .replace("play", "")
            .replace("music", "")
            .replace("song", "")
            .strip()
        )

        if not query:
            return "Resumed" if _media_key("play_pause") else "What should I play?"

        ytm = _client()
        if ytm is None:
            return "YouTube Music isn't authenticated yet."

        results = ytm.search(query, filter="songs", limit=1)
        if not results:
            return f"Couldn't find {query}"

        song = results[0]
        video_id = song.get("videoId")
        title = song.get("title", "song")
        artist = song.get("artists", [{}])[0].get("name", "")

        if video_id:
            webbrowser.open(f"https://music.youtube.com/watch?v={video_id}")

        return f"Playing {title}" + (f" by {artist}" if artist else "")

    return "Music command not recognized"
