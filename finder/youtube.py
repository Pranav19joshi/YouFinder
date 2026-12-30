"""All calls to YouTube's official Data API. Saves nothing: see store.py."""

import os
import re
from dataclasses import dataclass
from datetime import datetime
from itertools import batched
from zoneinfo import ZoneInfo

import requests

URL = "https://www.googleapis.com/youtube/v3/"
TIMEOUT = 30  # seconds
PER_CALL = 50  # the most videos YouTube allows in one call

DURATION = re.compile(r"P(?:(\d+)D)?(?:T(?:(\d+)H)?(?:(\d+)M)?(?:(\d+)S)?)?")
LIMIT_REASONS = {"quotaExceeded", "dailyLimitExceeded"}
# Nothing to read there, which isn't a fault.
NO_COMMENTS = {"commentsDisabled", "videoNotFound", "channelNotFound"}


class YouTubeError(Exception):
    """A call failed. The message is shown to the user."""

    def __init__(self, message: str, reason: str = "") -> None:
        super().__init__(message)
        self.reason = reason


class LimitError(YouTubeError):
    """A daily limit is used up."""


@dataclass
class Video:
    id: str
    title: str
    description: str
    channel: str
    channel_id: str
    length: int  # seconds; 0 for a live stream
    upload_date: str
    thumbnail: str
    short: bool = False  # a YouTube Short


@dataclass
class Channel:
    id: str
    name: str
    picture: str


def youtube_day(now: datetime | None = None) -> str:
    """The date in California, where YouTube resets its limits at midnight."""
    pacific = ZoneInfo("America/Los_Angeles")
    return (now.astimezone(pacific) if now else datetime.now(pacific)).date().isoformat()


def seconds(duration: str) -> int:
    """PT1H2M3S -> 3723"""
    match = DURATION.fullmatch(duration)
    if not match:
        return 0
    days, hours, minutes, secs = (int(part or 0) for part in match.groups())
    return ((days * 24 + hours) * 60 + minutes) * 60 + secs


def is_short(width: float, height: float, length: int, upload_date: str) -> bool:
    """YouTube's rule: upright or square, and up to 3 minutes, or 1 for older uploads."""
    longest = 180 if upload_date >= "2024-10-15" else 60
    return 0 < width <= height and 0 < length <= longest


class YouTube:
    def __init__(self, key: str | None = None) -> None:
        self._key = key or os.environ.get("YOUTUBE_API_KEY", "").strip()
        if not self._key:
            raise YouTubeError("YOUTUBE_API_KEY is empty. Paste your key into the .env file.")

    def _get(self, resource: str, **params) -> dict:
        try:
            # In a header, because error messages can include the web address.
            reply = requests.get(
                URL + resource, params=params, headers={"X-Goog-Api-Key": self._key}, timeout=TIMEOUT
            )
        except requests.RequestException as e:
            raise YouTubeError("Couldn't reach YouTube. Check your internet connection.") from e
        if reply.ok:
            return reply.json()
        self._fail(reply)

    @staticmethod
    def _fail(reply: requests.Response) -> None:
        try:
            error = reply.json()["error"]
            message = error["message"]
            reason = (error.get("errors") or [{}])[0].get("reason", "")
        except (ValueError, KeyError, TypeError):
            message, reason = f"error {reply.status_code}", ""
        if reason in LIMIT_REASONS or reply.status_code == 429:
            raise LimitError("YouTube's limit is used up for now.", reason)
        if "API key not valid" in message:
            raise YouTubeError("YouTube rejected the key. Check YOUTUBE_API_KEY in .env.", reason)
        if reason == "accessNotConfigured":
            raise YouTubeError("Turn on YouTube Data API v3 for your key's Google project.", reason)
        raise YouTubeError(f"YouTube said: {message}", reason)

    def search(self, phrase: str) -> list[str]:
        """Up to 50 video ids. Uses one of the 100 searches a day."""
        data = self._get("search", part="id", type="video", q=phrase, maxResults=PER_CALL)
        return [item["id"]["videoId"] for item in data.get("items", [])]

    def details(self, ids: list[str]) -> list[Video]:
        """Deleted and private videos are missing from the answer."""
        videos = []
        for group in batched(ids, PER_CALL):
            # With maxHeight, "player" says how wide each video is at that height.
            data = self._get("videos", part="snippet,contentDetails,player", maxHeight=720, id=",".join(group))
            videos += [self._video(item) for item in data.get("items", [])]
        return videos

    @staticmethod
    def _video(item: dict) -> Video:
        about = item["snippet"]
        pictures = about.get("thumbnails", {})
        picture = pictures.get("medium") or pictures.get("default") or {}
        length = seconds(item.get("contentDetails", {}).get("duration", ""))
        upload_date = about["publishedAt"][:10]
        player = item.get("player", {})
        width, height = float(player.get("embedWidth") or 0), float(player.get("embedHeight") or 0)
        return Video(
            id=item["id"],
            title=about["title"],
            description=about.get("description", ""),
            channel=about.get("channelTitle", ""),
            channel_id=about["channelId"],
            length=length,
            upload_date=upload_date,
            thumbnail=picture.get("url", ""),
            short=is_short(width, height, length, upload_date),
        )

    def channel(self, handle: str = "", channel_id: str = "") -> Channel | None:
        """A channel by its @handle or its id."""
        which = {"id": channel_id} if channel_id else {"forHandle": handle}
        items = self._get("channels", part="snippet", **which).get("items", [])
        if not items:
            return None
        about = items[0]["snippet"]
        picture = about.get("thumbnails", {}).get("medium", {}).get("url", "")
        return Channel(items[0]["id"], about["title"], picture)

    def search_channel(self, name: str) -> str | None:
        """The id of the best matching channel. Uses one of the 100 searches a day."""
        data = self._get("search", part="id", type="channel", q=name, maxResults=1)
        items = data.get("items", [])
        return items[0]["id"]["channelId"] if items else None

    def _comments(self, **params) -> list[dict]:
        try:
            data = self._get("commentThreads", part="snippet", textFormat="plainText", **params)
        except YouTubeError as e:
            if e.reason in NO_COMMENTS:
                return []
            raise
        return [item["snippet"] for item in data.get("items", [])]

    def top_comments(self, video_id: str, count: int = 20) -> list[str]:
        """Empty when comments are turned off."""
        threads = self._comments(videoId=video_id, order="relevance", maxResults=count)
        return [t["topLevelComment"]["snippet"]["textDisplay"] for t in threads]

    def channel_comments(self, channel_id: str, words: str) -> list[tuple[str, str]]:
        """Comments on a channel's videos that contain the words, as (video id, comment)."""
        threads = self._comments(
            allThreadsRelatedToChannelId=channel_id, searchTerms=words, maxResults=100
        )
        return [
            (t["videoId"], t["topLevelComment"]["snippet"]["textDisplay"])
            for t in threads
            if t.get("videoId")
        ]

    def uploads(self, channel_id: str, count: int = 200) -> list[str]:
        """The ids of a channel's newest videos."""
        channels = self._get("channels", part="contentDetails", id=channel_id).get("items", [])
        if not channels:
            return []
        playlist = channels[0]["contentDetails"]["relatedPlaylists"]["uploads"]
        ids, page = [], {}
        while len(ids) < count:
            data = self._get(
                "playlistItems", part="contentDetails", playlistId=playlist, maxResults=PER_CALL, **page
            )
            ids += [item["contentDetails"]["videoId"] for item in data.get("items", [])]
            if not data.get("nextPageToken"):
                break
            page = {"pageToken": data["nextPageToken"]}
        return ids[:count]
