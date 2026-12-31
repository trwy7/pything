import threading
import time
from collections.abc import Callable  # why cant this be in typing :(


class Artist:
    def __init__(self, platform: str, id: str, name: str):
        self.platform = platform
        self.id = id
        self.name = name


class Album:
    def __init__(
        self,
        platform: str,
        id: str,
        title: str,
        artists: list[Artist],
        art: str | None,
        accent: int | None,
    ):
        """Represents an album

        Args:
            platform (str): The platform that the album is on, e.g. "spotify"
            id (str): A platform unique ID for the album, if the service does not provide one, make one unique enough that it will always be different than all other songs, like an SHA hash of the metadata
            title (str): The album title
            artists (list[Artist]): A list of artists for the album
            art (str): A relative url to the album art of the album, must be relative to / on this server, e.x. /apps/music/image.png
        """
        self.platform = platform
        self.id = id
        self.title = title
        self.artists = artists
        self.art = art
        self.accent = accent


class Song:
    def __init__(
        self,
        platform: str,
        id: str,
        title: str,
        album: Album,
        artists: list[Artist],
        duration: int,
        isrc: str | None = None,
    ):
        """Represents a song

        Args:
            platform (str): The platform that the song is on, e.g. "spotify"
            id (str): A platform unique ID for the song, if the service does not provide one, make one unique enough that it will always be different than all other songs, like an SHA hash of the metadata
            title (str): The song title
            album (Album): The Album that represents the song
            artists (list[Artist]): A list of artists for the song
            duration (int): The duration of the song in milliseconds
            isrc (str | None): The ISRC code for the song, if available
        """
        self.platform = platform
        self.id = id
        self.title = title
        self.album = album
        self.artists = artists
        self.duration = duration
        self.isrc = isrc


class Playback:
    def __init__(self):
        self.song: Song | None = None
        self.playing: bool | None = None
        self.position: int | None = None
        self._position_updated_at = time.monotonic()
        self._lock = threading.Lock()
        self.listeners: list[Callable] = []

    def update(self, song: Song, playing: bool | None, position: int | None):
        with self._lock:
            self.song = song
            self.playing = playing
            self.position = position
            self._position_updated_at = time.monotonic()
            listeners = list(self.listeners)
        for listener in listeners:
            listener()

    def current_position(self) -> int | None:
        """Return the estimated current position in milliseconds."""
        with self._lock:
            if self.position is None:
                return None
            if not self.song or not self.playing:
                return self.position
            elapsed_ms = max(0, int((time.monotonic() - self._position_updated_at) * 1000))
            pos = self.position + elapsed_ms
            return min(pos, self.song.duration) if self.song.duration > 0 else pos

    def estimate_position(self):
        """Advance the reported position between provider updates."""
        with self._lock:
            now = time.monotonic()
            if self.song and self.playing and self.position is not None:
                elapsed_ms = max(0, int((now - self._position_updated_at) * 1000))
                pos = self.position + elapsed_ms
                self.position = (
                    min(pos, self.song.duration) if self.song.duration > 0 else pos
                )
            self._position_updated_at = now

    def reset(self):
        with self._lock:
            self.song = None
            self.playing = None
            self.position = None
            self._position_updated_at = time.monotonic()
            listeners = list(self.listeners)
        for listener in listeners:
            listener()

    def on_update(self, func: Callable):
        self.listeners.append(func)
        return func


playback = Playback()
