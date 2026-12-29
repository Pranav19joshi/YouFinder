"""From a clue to saved videos: phrases, then searches, then details.

Try it: uv run python -m finder.fetch "man falls off a boat while waving"
"""

import asyncio
import hashlib
import json
import sys
from dataclasses import dataclass

from dotenv import load_dotenv

from finder.llm.base import LLMError, LLMProvider, load_prompt
from finder.llm.providers import make_provider
from finder.queries import make_phrases
from finder.store import Store, tidy
from finder.youtube import LimitError, Video, YouTube, YouTubeError, youtube_day

DAILY_SEARCHES = 90  # YouTube allows 100; the rest is a safety margin


@dataclass
class Found:
    videos: list[Video]
    new_searches: int
    limit_reached: bool  # some phrases weren't searched
    places: dict[str, int]  # {video id: its best place in the results, 0 is first}


async def get_phrases(
    store: Store,
    provider: LLMProvider,
    clue: str,
    answers: dict[str, str] | None = None,
    count: int = 4,
    used: list[str] = (),
) -> list[str]:
    """Saved phrases when nothing has changed, because Claude words them differently each time."""
    inputs = [load_prompt("queries"), tidy(clue), answers or {}, count, list(used)]
    key = hashlib.sha256(json.dumps(inputs).encode()).hexdigest()
    phrases = store.phrases(key)
    if phrases is None:
        phrases = await make_phrases(provider, clue, answers, count, used)
        store.save_phrases(key, phrases)
    return phrases


def spend_search(store: Store) -> None:
    """Call this before a search, because a failed one can count too."""
    day = youtube_day()
    if store.searches_used(day) >= DAILY_SEARCHES:
        raise LimitError(f"Today's {DAILY_SEARCHES} searches are used up. They reset at midnight in California.")
    store.count_search(day)


def search(store: Store, youtube: YouTube, phrase: str) -> tuple[list[str], bool]:
    """The video ids, and whether this used a new search."""
    saved = store.search(phrase)
    if saved is not None:
        return saved, False
    spend_search(store)
    ids = youtube.search(phrase)
    store.save_search(phrase, ids)
    return ids, True


def find_videos(store: Store, youtube: YouTube, phrases: list[str]) -> Found:
    """Every different video for these phrases. At the limit, returns what it has so far."""
    ids, new_searches, limit, places = [], 0, None, {}
    for phrase in phrases:
        try:
            found, is_new = search(store, youtube, phrase)
        except LimitError as e:
            limit = e  # keep going: later phrases may be saved
            continue
        ids += found
        for place, video_id in enumerate(found):
            places[video_id] = min(place, places.get(video_id, place))
        new_searches += is_new
    if limit and not ids:
        raise limit

    return Found(get_videos(store, youtube, ids), new_searches, limit is not None, places)


def get_videos(store: Store, youtube: YouTube, ids: list[str]) -> list[Video]:
    """The details of these videos, without duplicates."""
    ids = list(dict.fromkeys(ids))
    saved = store.videos(ids)
    store.save_videos(youtube.details([i for i in ids if i not in saved]))
    return list(store.videos(ids).values())


def main() -> None:
    sys.stdout.reconfigure(encoding="utf-8")
    load_dotenv()
    clue = " ".join(sys.argv[1:]).strip() or input("What happened, or what was said? ").strip()
    if not clue:
        sys.exit("Type a clue first.")

    store = Store()
    try:
        youtube = YouTube()  # first, so a missing key doesn't waste a Claude call
        phrases = asyncio.run(get_phrases(store, make_provider(), clue))
        found = find_videos(store, youtube, phrases)
        used = store.searches_used(youtube_day())
    except (LLMError, YouTubeError) as e:
        sys.exit(str(e))
    finally:
        store.close()

    for video in found.videos:
        name = " ".join(f"{video.title} [{video.channel}]".split())  # some contain line breaks
        print(f"{video.length // 60:>4}:{video.length % 60:02}  {name}")
    print("\nPhrases:", *(f"  {phrase}" for phrase in phrases), sep="\n")
    print(f"\n{len(found.videos)} different videos. New searches: {found.new_searches}.", end=" ")
    print(f"Used today: {used} of {DAILY_SEARCHES}.")
    if found.limit_reached:
        print("Today's searches ran out, so some phrases weren't searched.")


if __name__ == "__main__":
    main()
