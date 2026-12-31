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

## Architecture

```mermaid
flowchart TB
    Page["<b>Web page</b><br>HTML, CSS, JavaScript"]
    Server["<b>Server</b><br>app.py, Flask"]
    Core["<b>Controller</b><br>finder/game.py<br>ask, search or show?"]
    Scoring["<b>Scoring</b><br>finder/scoring.py<br>chances and best question"]
    Sources["<b>Sources</b><br>finder/sources.py"]
    YouTube["<b>YouTube Data API</b><br>videos and comments"]
    Claude["<b>Claude</b><br>search phrases and labels"]
    Groq["<b>Groq</b><br>reads typed answers"]
    Model["<b>Local model</b><br>picks the closest videos"]
    DB[("<b>SQLite</b><br>saved searches,<br>videos and labels")]

    Page <--> Server
    Server <--> Core
    Scoring <--> Core
    Core <--> Sources
    Sources --> YouTube
    Sources --> Claude
    Sources --> Groq
    Sources --> Model
    Sources --> DB
```

The controller decides what happens next, and the scoring is plain maths with no AI in it. Everything from outside
comes through one place, so an AI can be swapped without touching the rest.

| File | What it does |
|---|---|
| [web/](web) | The page: shows the current step and sends back your answer |
| [app.py](app.py) | Runs each step in the background while the page asks how it's going |
| [finder/game.py](finder/game.py) | Decides whether to ask, search again or show videos |
| [finder/scoring.py](finder/scoring.py) | Works out every video's chance and the best next question |
| [finder/sources.py](finder/sources.py) | The one door to YouTube, the AIs and the database |
| [finder/shortlist.py](finder/shortlist.py) | Compares videos with your clue, on your own computer |
| [finder/labels.py](finder/labels.py) | Has Claude label each video |
| [finder/reader.py](finder/reader.py) | Turns your typed words into options |
| [finder/people.py](finder/people.py) | Works out who the person is |
| [finder/store.py](finder/store.py) | Saves searches, videos and labels, so repeats are quick |
| [data/questions.json](data/questions.json) | Every question and its options |
| [prompts/](prompts) | What the AIs are told to do |

## How it works

```mermaid
flowchart LR
    A[Your clue] --> B[4 YouTube<br>searches]
    B --> C[Up to 200<br>videos]
    C --> D[Closest 40<br>get labels]
    D --> E{Sure<br>enough?}
    E -->|no| F[Ask the best<br>question]
    F --> E
    E -->|yes| G[Show five<br>videos]
    G -->|none of these| H[Search again]
    H --> D
```

1. **Search.** Claude turns your clue into four search phrases, and each one brings back up to 50 videos. Shorts
   and duplicates are dropped.
2. **Shortlist.** A small model on your computer compares every video with your clue and keeps about 40.
3. **Label.** Claude reads each video's title, description and top comments, and labels it for the questions, such
   as *place: Street* or *mood: Funny*. It also says how sure it is.
4. **Ask.** The app picks the question that should rule out the most videos. If you type your answer, Groq turns it
   into chances, such as *Talking to camera 80%, Gaming 20%*.
5. **Score.** Videos that match your answer go up and the others go down.
6. **Show.** You see five videos once they reach an 80% chance together, after seven questions, or when no question
   would help.
7. **Try again.** If none is right, those five are removed and it searches again with your answers. It stops after
   five rounds or 20 questions.

**If you know someone in it,** it asks about them first and shows six creators at a time. Pick one and it searches
their channel. If they aren't there, it carries on with what you told it.

### How the scoring works

It's Bayesian: each answer multiplies a video's chance by how well that video fits. Say you pick *Gaming* from nine
options:

| The video's label | Its chance is multiplied by |
|---|---|
| Gaming, very sure | 0.82 |
| No label | 0.11 |
| Something else, very sure | 0.02 |

The chances are then scaled to add up to 100% again. A wrong answer pushes a video down but never removes it, so one
mistake doesn't lose the right one. Some of the total, 20% at the start, is also kept for "we haven't found it yet".
If that grows to 40%, the app searches again early.
