# Video Finder

Finds a YouTube video you half remember. Type a vague clue, answer a few quick questions, and it shows five
videos. If none is right, it searches again with everything it has learnt.

## How it works

1. Claude turns the clue into four search phrases, and YouTube returns up to 200 videos.
2. A small embedding model on your computer keeps the best 40.
3. Claude labels each one from its title, description and comments, such as `place | Street | high`.
4. You answer in your own words or tap an option. An AI turns typed words into a chance for each option, such
   as Nature 80%, Street 20%, so an unclear answer isn't forced to one side.
5. Bayesian scoring updates every video's chance after each answer. It then asks the question expected to
   remove the most uncertainty.
6. It shows five videos. After "None", it searches again, for up to five rounds and 20 questions.

If you know someone in the clip, it works out who first, shows six faces, then looks through their channel.

The AI only suggests, labels and reads typed answers. The choice of question and the ranking are plain code in
[finder/scoring.py](finder/scoring.py), which knows nothing about YouTube or Claude.

The web page is plain HTML, CSS and JavaScript in [web/](web). [app.py](app.py) is a small Flask server that runs
the games and tells the page what to show.

## Set up

You need Python 3.12, [uv](https://docs.astral.sh/uv/), [Claude Code](https://claude.com/claude-code) signed
in, and a free YouTube Data API v3 key.

1. Create a file called `.env`:

   ```
   LLM_PROVIDER=claude
   YOUTUBE_API_KEY=your_key_here
   ```

   To have typed answers read by Groq, which is quicker, add a free key from
   [console.groq.com](https://console.groq.com/keys) as `GROQ_API_KEY=your_key_here`. If Groq
   stops working or its free limit runs out, Claude takes over. You can also switch in the page's Settings, or
   set `ANSWER_PROVIDER=claude`.

2. Run `uv sync`. The first game also downloads the embedding model (0.22 GB).

| Command | What it does |
|---|---|
| `uv run app.py` | The web page, at http://localhost:8501. On Windows, `run.bat` also opens it |
| `uv run play.py` | The game in the terminal, with the scores |
| `uv run python -m pytest` | The tests, which use no searches or AI |
| `uv run eval.py` | Plays the practice clues in `data/clues.json` |
| `uv run python -m finder.people --build` | Rebuilds the list of well-known creators |

## Results

Not measured yet. The final test needs 15 unseen clues collected by hand from solved posts, and its table
will go here.

`data/clues_sample.json` has four famous clips for checking that everything runs. They are too easy to say
anything about accuracy.

## Limits

- YouTube allows 100 searches a day. The app stops at 90, and a full game uses up to 14.
- If YouTube's search never returns the video, no question can find it.
- Claude reads text only, so it often can't tell looks, clothing or how a clip ended.
- New and small creators may not be recognised.
- YouTube Shorts are left out: upright or square videos up to 3 minutes long.
- Saved YouTube data is deleted after 30 days.

## Putting it online

Set `FINDER_PUBLIC=1`, `LLM_PROVIDER=gemini`, `GEMINI_API_KEY` and `YOUTUBE_API_KEY` in the host's secrets.
The public version refuses to use Claude, because other people's games shouldn't run on a personal account.
Groq works too, but its free limit makes labelling slow.

Set `HOST=0.0.0.0` and `PORT` if the host asks for them.

Before sharing it, read section III.E.4 of the
[YouTube API Developer Policies](https://developers.google.com/youtube/terms/developer-policies) about data
derived from YouTube, because the app saves labels for videos.
