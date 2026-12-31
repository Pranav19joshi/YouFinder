<div align="center">

<img src="web/icon.svg" alt="" width="80">

# Video Finder

**Half remember a YouTube video? Describe it, answer a few questions and find it.**

<img src="docs/demo.webp" alt="Finding a video from the clue: a guy in a quiz gets asked what cows drink and he says milk" width="100%">

</div>

## What it does

1. **Describe what you remember.** You don't need the title or the channel.
2. **Answer a few questions.** Tap an option or type your own words.
3. **Get five videos.** If none is right, it searches again with everything you've told it.

If you know someone in the video, it can help you work out who, then look through their channel.

## Screenshots

Looking for Vikkstar's "to be fair though" clip, without typing his name:

| Answer questions | Look for the person | Find the video |
|---|---|---|
| <img src="docs/question.webp" alt="A question about where the person is from"> | <img src="docs/faces.webp" alt="Six well-known creators to pick from"> | <img src="docs/results.webp" alt="Five videos, with the right clip first"> |

## Set up

You need Python 3.12, [uv](https://docs.astral.sh/uv/) and [Claude Code](https://claude.com/claude-code), signed in.

**1.** Get the code:

```
git clone https://github.com/Pranav19joshi/YouFinder.git
cd YouFinder
uv sync
```

**2.** Make a file called `.env` in that folder with your keys:

```
LLM_PROVIDER=claude
YOUTUBE_API_KEY=your_key_here
GROQ_API_KEY=your_key_here
```

Get them free from [Google Cloud](https://console.cloud.google.com/apis/library/youtube.googleapis.com) and
[Groq](https://console.groq.com/keys).

**3.** Run `uv run app.py` and open http://localhost:8501. On Windows, just double-click `run.bat`.

## How it works

AI turns your clue into YouTube searches and labels the 40 closest videos. Each answer then raises or lowers every
video's chance of being the one, and the next question is the one that should narrow them down most.

Claude does the searching and labelling. Groq reads your typed answers, and Claude takes over if it runs out.

## Limits

- YouTube allows about 90 searches a day here, and one hard-to-find video can use 14.
- It reads titles, descriptions and comments. It can't watch the videos.
- YouTube Shorts are left out.
- Accuracy hasn't been measured yet.
