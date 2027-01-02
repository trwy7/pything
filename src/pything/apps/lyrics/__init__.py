import re
import xml.etree.ElementTree as ET
from threading import Lock

import requests
from _pything_apps.music.types import playback  # TODO: maybe figure out typing

from pything.app import App
from pything.settings import BooleanSetting, StringSetting
from pything.web import render_template, request

from .lyricsfile import LyricsfileError, parse_lyricsfile

# WARNING: a lot of the lyricsparsing code in this app is AI generated

app = App(
    [
        StringSetting("base_url", "LRCLIB base URL", "https://lrclib.net"),
        BooleanSetting("lrcred", "Use lrc.red for lyrics", False),
        BooleanSetting("word_sync", "Use word/syllable synced lyrics", False),
        BooleanSetting("showattribution", "Show attribution for lyrics", True),
    ]
)
USER_AGENT = "PYThingLyrics/1.0 ( https://github.com/trwy7/pything )"
current_lrc: tuple[str, list[str]] | tuple[str, list[dict]] | tuple[str, str] = ("", "")
current_source: str | None = None
attempt_again = False
get_lrc_lock = Lock()


@app.blueprint.route("/launch")
def launch():
    return render_template(
        f"{app.dirname}/pages/lyrics.html",
        show_attribution=app.settings["showattribution"].get_value(),
        word_sync=app.settings["word_sync"].get_value(),
    )


@app.on_setting_update
@app.on_setting_modify
def on_setting_change(changed: dict[str, object]):
    if "word_sync" in changed:
        app.send("word_sync", bool(changed["word_sync"]))


def _ttml_time(value: str) -> int:
    """Convert a TTML clock value to milliseconds."""
    value = value.strip()
    if ":" in value:
        parts = value.split(":")
        seconds = float(parts[-1]) + int(parts[-2]) * 60
        if len(parts) == 3:
            seconds += int(parts[0]) * 3600
    else:
        seconds = float(value.removesuffix("s"))
    return round(seconds * 1000)


def _xml_attr(element, name: str) -> str | None:
    return next(
        (
            value
            for key, value in element.attrib.items()
            if key.rsplit("}", 1)[-1] == name
        ),
        None,
    )


def _is_background(element) -> bool:
    return _xml_attr(element, "role") == "x-bg"


def _element_text(element, skip_background: bool = False) -> str:
    parts = [element.text or ""]
    for child in element:
        if not (skip_background and _is_background(child)):
            parts.append(_element_text(child, skip_background))
        parts.append(child.tail or "")
    return "".join(parts).strip()


def _element_times(element) -> tuple[int | None, int | None]:
    starts, ends = [], []
    for node in element.iter():
        begin, end = _xml_attr(node, "begin"), _xml_attr(node, "end")
        try:
            if begin is not None:
                starts.append(_ttml_time(begin))
            if end is not None:
                ends.append(_ttml_time(end))
        except ValueError:
            continue
    return min(starts, default=None), max(ends, default=None)


def _extract_timed_words(
    element,
    default_end: int | None = None,
    skip_background: bool = False,
) -> list[dict]:
    """Extract timed word/syllable spans from a TTML element, preserving spacing."""
    words: list[dict] = []

    def walk(node):
        for child in node:
            if skip_background and _is_background(child):
                continue
            begin_attr = _xml_attr(child, "begin")
            end_attr = _xml_attr(child, "end")
            if begin_attr is not None:
                try:
                    start = _ttml_time(begin_attr)
                    end = _ttml_time(end_attr) if end_attr is not None else default_end
                except ValueError:
                    walk(child)
                    continue
                word_text = _element_text(child, skip_background=skip_background)
                if word_text:
                    tail = re.sub(r"\s+", " ", child.tail or "")
                    words.append(
                        {
                            "time": start,
                            "end": end,
                            "text": word_text,
                            "tail": tail,
                        }
                    )
            else:
                walk(child)

    walk(element)
    if words:
        words[-1]["tail"] = ""
    for i, word in enumerate(words):
        if word["end"] is None:
            word["end"] = (
                words[i + 1]["time"] if i + 1 < len(words) else default_end
            )
    return words


def _parse_lrcred_ttml(content: bytes) -> list[dict]:
    """Parse timed TTML lines, retaining speaker, word timings, and background vocals."""
    root = ET.fromstring(content)
    body = next(
        (node for node in root.iter() if node.tag.rsplit("}", 1)[-1] == "body"), root
    )
    body_agent = _xml_attr(body, "agent")
    rows = []

    for div in (node for node in body.iter() if node.tag.rsplit("}", 1)[-1] == "div"):
        if _xml_attr(div, "songPart") == "Instrumental":
            continue
        div_agent = _xml_attr(div, "agent") or body_agent
        for paragraph in (node for node in div if node.tag.rsplit("}", 1)[-1] == "p"):
            line_start, line_end = _element_times(paragraph)
            line_start = (
                _ttml_time(_xml_attr(paragraph, "begin"))
                if _xml_attr(paragraph, "begin")
                else line_start
            )
            line_end = (
                _ttml_time(_xml_attr(paragraph, "end"))
                if _xml_attr(paragraph, "end")
                else line_end
            )
            text = _element_text(paragraph, skip_background=True)
            words = _extract_timed_words(
                paragraph, default_end=line_end, skip_background=True
            )
            agent = _xml_attr(paragraph, "agent") or div_agent
            backgrounds = []

            def collect_backgrounds(
                parent,
                backgrounds=backgrounds,  # lint things
                default_start=line_start,  # lint things
                default_end=line_end,  # lint things
            ):
                for child in parent:
                    if _is_background(child):
                        bg_text = _element_text(child)
                        if bg_text:
                            bg_start, bg_end = _element_times(child)
                            resolved_end = (
                                bg_end if bg_end is not None else default_end
                            )
                            bg_words = _extract_timed_words(
                                child, default_end=resolved_end
                            )
                            backgrounds.append(
                                {
                                    "time": bg_start
                                    if bg_start is not None
                                    else default_start,
                                    "end": resolved_end,
                                    "text": bg_text,
                                    "words": bg_words,
                                }
                            )
                    else:
                        collect_backgrounds(child)

            collect_backgrounds(paragraph)
            if not text and not backgrounds:
                continue
            if line_start is None:
                line_start = min(
                    (bg["time"] for bg in backgrounds if bg["time"] is not None),
                    default=0,
                )
            rows.append(
                {
                    "time": line_start,
                    "end": line_end,
                    "text": text,
                    "words": words,
                    "speaker": agent,
                    "opposite": agent in {"v2", "v2000"},
                    "background": backgrounds,
                }
            )

    return sorted(rows, key=lambda row: row["time"])


def _fetch_lrcred(cpbs) -> list[dict] | None:
    """Fetch and parse lrc.red TTML lyrics, returning None if unavailable."""
    headers = {"User-Agent": USER_AGENT}
    isrc = cpbs.isrc
    app.logger.debug(
        "Fetching lrc.red lyrics for '%s' (ISRC: %s)",
        cpbs.title,
        isrc or "not available",
    )
    try:
        if not isrc:
            # TODO: Cache ISRC lookups and move this into a seperate app so apps that also require ISRCs can use it without duplicating the logic.
            # Search lrc.red for the ISRC if not available from the provider
            app.logger.debug("Searching lrc.red for ISRC of '%s'", cpbs.title)
            mb_response = requests.get(
                "https://lrc.red/search.json",
                params={"q": f"{cpbs.title} {cpbs.artists[0].name}"},
                headers=headers,
                timeout=10,
            )
            if mb_response.status_code == 200:
                mb_data = mb_response.json()
                if mb_data.get("hits"):
                    for hit in mb_data["hits"]:
                        if hit.get("isrc") and hit['title'].split(' - ')[0].split(' (')[0] == cpbs.title.split(' - ')[0].split(' (')[0] and cpbs.artists[0].name in hit['artist'] and abs(hit['duration'] - cpbs.duration / 1000) <= 2: # TODO: include album name at some point # FIXME: this artist match is not very good
                                app.logger.debug(
                                    "Found ISRC %s for '%s' on lrc.red", isrc, cpbs.title
                                )
                                isrc = hit["isrc"]
                                break
            else:
                app.logger.warning(
                    "Could not search lrc.red for ISRC of '%s': %s",
                    cpbs.title,
                    mb_response.text,
                )
        if not isrc:
            app.logger.debug(
                "No ISRC found on lrc.red for '%s': %s",
                cpbs.title,
                mb_response.text,
            )
            return None

        app.logger.debug("Fetching lrc.red TTML for ISRC %s", isrc)
        response = requests.get(
            f"https://lrc.red/s/{isrc}.ttml", headers=headers, timeout=10
        )
        app.logger.debug("lrc.red TTML request returned HTTP %s", response.status_code)
        if response.status_code != 200:
            return None
        app.logger.debug(
            "Parsing lrc.red TTML response (%d bytes)", len(response.content)
        )
        lyrics = _parse_lrcred_ttml(response.content)
        app.logger.debug(
            "Parsed %d TTML lyric lines for '%s' (%d with background vocals)",
            len(lyrics),
            cpbs.title,
            sum(bool(line["background"]) for line in lyrics),
        )
        return lyrics or None
    except (requests.RequestException, ValueError, ET.ParseError, TypeError):
        app.logger.warning("Could not fetch or parse lrc.red lyrics", exc_info=True)
        return None


def _send_lyrics(lyrics, source: str | None = None, to=None):
    app.send("lyrics", lyrics, to=to)
    app.send("attribution", source, to=to)


def get_current_lrc() -> list[str] | list[dict] | str:
    global current_lrc, current_source, attempt_again
    cpbs = playback.song  # should avoid race conditions
    if not cpbs:
        app.logger.debug("No song is currently playing; returning empty lyrics")
        return "Nothing is playing right now"
    if not cpbs.artists:
        app.logger.debug("Song '%s' has no artists; skipping lyrics search", cpbs.title)
        message = "This song has no artists"
        if playback.song and cpbs.id == playback.song.id:
            current_lrc = (cpbs.id, message)
            current_source = None
            _send_lyrics(message)
        return message
    if not cpbs.album or not cpbs.album.title:  # assume misc media that isnt a song
        app.logger.debug("Skipping lyrics search for '%s' (no album title)", cpbs.title)
        message = "Skipped search for '" + cpbs.title + "'"
        if playback.song and cpbs.id == playback.song.id:
            current_lrc = (cpbs.id, message)
            current_source = None
            _send_lyrics(message)
        return message
    if not attempt_again and current_lrc and cpbs.id == current_lrc[0]:
        app.logger.debug("Using cached lyrics for song '%s'", cpbs.title)
        return current_lrc[1]
    with get_lrc_lock:
        if not attempt_again and current_lrc and cpbs.id == current_lrc[0]:
            app.logger.debug("Using cached lyrics for song '%s'", cpbs.title)
            return current_lrc[1]
        attempt_again = False

        # Prefer lrc.red when enabled, but use LRCLIB whenever it has no usable TTML.
        if app.settings["lrcred"].get_value():
            app.logger.debug("Trying lrc.red for song '%s'", cpbs.title)
            lyr = _fetch_lrcred(cpbs)
            if lyr:
                app.logger.debug("Found lyrics on lrc.red for song '%s'", cpbs.title)
                if playback.song and cpbs.id == playback.song.id:
                    current_lrc = (cpbs.id, lyr)
                    current_source = "lrc.red"
                    _send_lyrics(lyr, current_source)
                return lyr
            app.logger.debug(
                "lrc.red had no usable lyrics for '%s'; falling back to LRCLIB",
                cpbs.title,
            )

        app.logger.debug("Fetching LRCLIB lyrics for '%s'", cpbs.title)
        params = {
            "track_name": cpbs.title,
            "artist_name": cpbs.artists[0].name,
            "album_name": cpbs.album.title,
            "duration": int(cpbs.duration / 1000),
        }
        app.logger.debug("LRCLIB request params: %s", params)
        req = requests.get(
            f"{app.settings['base_url'].get_value()}/api/get",
            params=params,
            headers={"User-Agent": USER_AGENT},
        )
        app.logger.debug(
            "LRCLIB request returned HTTP %s for '%s'", req.status_code, cpbs.title
        )
        if req.status_code == 429:
            message = f"Rate limited while getting lyrics for '{cpbs.title}' by '{cpbs.artists[0].name}'"
            app.logger.warning("%s: %s", message, req.status_code)
            if playback.song and cpbs.id == playback.song.id:
                current_lrc = (cpbs.id, message)
                current_source = None
                _send_lyrics(message)
            return message

        match = None
        if req.status_code not in [200, 404]:
            message = (
                f"Failed to get lyrics for '{cpbs.title}' by '{cpbs.artists[0].name}'"
            )
            app.logger.warning(
                "Could not get lyrics for '%s' by '%s': %s for %s",
                cpbs.title,
                cpbs.artists[0].name,
                req.status_code,
                req.text,
            )
            if playback.song and cpbs.id == playback.song.id:
                current_lrc = (cpbs.id, message)
                current_source = None
                _send_lyrics(message)
            attempt_again = True
            return message
        if req.status_code == 404:
            app.logger.debug(
                "LRCLIB exact match returned 404 for '%s', falling back to loose search",
                cpbs.title,
            )
            search_req = requests.get(
                f"{app.settings['base_url'].get_value()}/api/search",
                params={
                    "track_name": cpbs.title,
                    "artist_name": cpbs.artists[0].name,
                    "album_name": cpbs.album.title,
                },
                headers={"User-Agent": USER_AGENT},
            )
            if search_req.status_code == 429:
                message = f"Rate limited while searching lyrics for '{cpbs.title}' by '{cpbs.artists[0].name}'"
                app.logger.warning("%s: %s", message, search_req.status_code)
                if playback.song and cpbs.id == playback.song.id:
                    current_lrc = (cpbs.id, message)
                    current_source = None
                    _send_lyrics(message)
                return message

            if search_req.status_code == 200:
                target_title = cpbs.title.split(" - ")[0].split(" (")[0]
                target_album = cpbs.album.title.split(" - ")[0].split(" (")[0]
                target_artist = cpbs.artists[0].name
                target_duration = cpbs.duration / 1000

                for hit in search_req.json():
                    hit_title = hit.get("trackName", "").split(" - ")[0].split(" (")[0]
                    hit_album = hit.get("albumName", "").split(" - ")[0].split(" (")[0]
                    hit_artist = hit.get("artistName", "")
                    hit_duration = hit.get("duration")

                    if (
                        hit_title == target_title
                        and target_artist in hit_artist # good enough
                        and hit_album == target_album
                        and hit_duration is not None
                        and abs(hit_duration - target_duration) <= 2
                    ):
                        app.logger.debug(
                            "Found matching LRCLIB hit for '%s': "
                            "title=%r (target %r), artist=%r (target %r), "
                            "album=%r (target %r), duration=%r (target %r)",
                            cpbs.title,
                            hit_title,
                            target_title,
                            hit_artist,
                            target_artist,
                            hit_album,
                            target_album,
                            hit_duration,
                            target_duration,
                        )
                        match = hit
                        break
                    else:
                        duration_matches = (
                            hit_duration is not None
                            and abs(hit_duration - target_duration) <= 2
                        )
                        app.logger.debug(
                            "LRCLIB hit did not match '%s': "
                            "title_match=%s (hit %r, target %r), "
                            "artist_match=%s (hit %r, target %r), "
                            "album_match=%s (hit %r, target %r), "
                            "duration_match=%s (hit %r, target %r)",
                            cpbs.title,
                            hit_title == target_title,
                            hit_title,
                            target_title,
                            target_artist in hit_artist,
                            hit_artist,
                            target_artist,
                            hit_album == target_album,
                            hit_album,
                            target_album,
                            duration_matches,
                            hit_duration,
                            target_duration,
                        )

            if not match:
                message = (
                    f"No matching lyrics for '{cpbs.title}' by '{cpbs.artists[0].name}'"
                )
                app.logger.debug("%s: %s", message, search_req.status_code)
                if playback.song and cpbs.id == playback.song.id:
                    current_lrc = (cpbs.id, message)
                    current_source = None
                    _send_lyrics(message)
                return message
        app.logger.debug("Parsing LRCLIB response for '%s'", cpbs.title)
        data = match if match is not None else req.json()
        raw_lyricsfile = data.get("lyricsfile")
        if not isinstance(raw_lyricsfile, str) or not raw_lyricsfile.strip():
            app.logger.warning(
                "LRCLIB response for '%s' by '%s' did not include a lyricsfile",
                cpbs.title,
                cpbs.artists[0].name,
            )
            lyr: list[str] | list[dict] | str = (
                f"No lyricsfile returned for '{cpbs.title}' by '{cpbs.artists[0].name}'"
            )
        else:
            try:
                parsed = parse_lyricsfile(raw_lyricsfile)
            except LyricsfileError as exc:
                app.logger.warning(
                    "Failed to parse LRCLIB lyricsfile for '%s' by '%s': %s",
                    cpbs.title,
                    cpbs.artists[0].name,
                    exc,
                )
                lyr = f"Failed to parse lyrics for '{cpbs.title}' by '{cpbs.artists[0].name}'"
            else:
                for warning in parsed.warnings:
                    app.logger.debug(
                        "Lyricsfile warning for '%s': %s", cpbs.title, warning
                    )
                if parsed.kind == "instrumental":
                    app.logger.debug("Track '%s' is instrumental", cpbs.title)
                    lyr = "Song is instrumental"
                elif parsed.kind == "plain":
                    app.logger.debug(
                        "Parsed %d plain lyric lines from LRCLIB for '%s'",
                        len(parsed.plain),
                        cpbs.title,
                    )
                    lyr = parsed.plain
                else:
                    app.logger.debug(
                        "Parsed %d %s lyric lines from LRCLIB for '%s'",
                        len(parsed.lines),
                        parsed.kind,
                        cpbs.title,
                    )
                    lyr = parsed.lines
        if playback.song and cpbs.id == playback.song.id:
            current_lrc = (cpbs.id, lyr)
            current_source = "lrclib.net" if isinstance(lyr, list) else None
            _send_lyrics(lyr, current_source)
        return lyr


@playback.on_update
def on_pb_change():
    if app.should_poll():
        app.logger.debug("Playback changed; sending updated lyrics and music info")
        get_current_lrc()
        app.send("music", [playback.current_position(), playback.playing])

@app.on("updatepb")
def resync_pb(_):
    if app.should_poll():
        app.logger.debug("Client requested playback update; sending music info")
        app.send("music", [playback.current_position(), playback.playing], to=request.sid)

@app.on("open")
def send_lrc(_):
    app.logger.debug("Client connected; sending current lyrics and music info")
    lyrics = get_current_lrc()
    app.send("word_sync", bool(app.settings["word_sync"].get_value()), to=request.sid)
    app.send("lyrics", lyrics, to=request.sid)
    app.send(
        "attribution",
        current_source if isinstance(lyrics, list) else None,
        to=request.sid,
    )
    app.send("music", [playback.current_position(), playback.playing], to=request.sid)
