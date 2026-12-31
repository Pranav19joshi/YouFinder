// Draws the game. app.py decides everything: this file shows its state and sends back what was pressed.

const $ = (id) => document.getElementById(id);

const EXAMPLES = [
  "A dog chases deer through a park while its owner shouts its name",
  "A little boy is still dizzy after the dentist and asks if this is real life",
  "Friends build a raft out of rubbish and it sinks straight away",
];

let now = null; // the last state from the server
let drawn = ""; // what the panel shows, so typing isn't wiped by a redraw
let polling = 0;
let sentAt = 0;

/** Makes an element. Text is always set as text, never as HTML. */
function h(tag, props = {}, ...children) {
  const el = document.createElement(tag);
  for (const [name, value] of Object.entries(props)) {
    if (name === "class") el.className = value;
    else if (name.startsWith("on")) el.addEventListener(name.slice(2), value);
    else if (name in el && name !== "list") el[name] = value;
    else el.setAttribute(name, value);
  }
  el.append(...children.filter(Boolean));
  return el;
}

// Talking to the server

async function call(path, body) {
  const options = body && {
    method: "POST", headers: { "Content-Type": "application/json" }, body: JSON.stringify(body),
  };
  const reply = await fetch(path, options);
  if (!reply.ok) throw Object.assign(new Error(reply.statusText), { status: reply.status });
  return reply.json();
}

/** Sends one action, then follows it until it's done. */
async function send(action, more = {}) {
  if (!now || now.busy) return;
  $("panel").classList.add("waiting");
  now.busy = true;
  const { id, turn } = now;
  await follow(() => call(`/api/games/${id}`, { turn, action, ...more }));
}

async function follow(first) {
  const mine = ++polling;
  sentAt = Date.now();
  let ask = first;
  let wait = 60;
  while (mine === polling) {
    try {
      const state = await ask();
      if (mine !== polling) return;
      now = state;
      draw();
      if (!state.busy) break;
      ask = () => call(`/api/games/${now.id}`);
    } catch (e) {
      if (mine !== polling) return;
      if (e.status === 404) return leave("That search has ended. Start a new one.");
      if (e.status) ask = now?.id ? () => call(`/api/games/${now.id}`) : ask;
      show("offline", "solo", problem("I can't reach the app. Check that its window is still open. I'll keep trying."));
      wait = 2000;
    }
    await new Promise((done) => setTimeout(done, wait));
    wait = Math.min(Math.max(wait, 60) * 1.6, 1000);
  }
}

function leave(message = "") {
  polling++;
  now = null;
  history.pushState(null, "", "/");
  drawStart(message);
}

// Drawing

/** layout: "watch" for a player with things beside it, or "solo" for one thing in the middle. */
function show(key, layout, ...children) {
  if (key === drawn) return;
  drawn = key;
  $("panel").className = layout;
  $("panel").replaceChildren(...children.filter(Boolean));
}

/** The red player that everything happens in. */
const screen = (...children) => h("section", { class: "screen" }, ...children);

/** The user's clue and answers so far, like the title and tags under a video. */
const about = () => h("div", { class: "about" },
  ...notes(),
  h("h2", {}, `“${now.clue}”`),
  now.known?.length && h("ul", { class: "known", "aria-label": "Your answers so far" }, ...now.known.map((text) => h("li", {}, text))));

const problem = (text) => text && h("p", { class: "note problem", role: "alert" }, text);
const notes = () => now.notes.map((note) => h("p", { class: "note" }, note));
const startAgain = () => h("button", { class: "link", type: "button", onclick: () => leave() }, "Start again");
const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function draw() {
  if (now.step === "failed") return drawStart(now.problem, now.clue, now.knows);
  if (now.reader) pickReader(now.reader);
  if (now.busy) {
    if (Date.now() - sentAt < 700 && drawn && drawn !== "start") return; // quick answers shouldn't flicker
    show(`busy ${now.status}`, "watch",
      screen(h("div", { class: "ask" },
        h("h1", { role: "status" }, now.status),
        h("p", {}, now.status.startsWith("Reading about") ? "This is the slow part. It can take a minute." : "Won't be long.")),
      h("div", { class: "scrub looping" }, h("i"))),
      h("div", { class: "options", "aria-hidden": "true" }, ...Array.from({ length: 8 }, () => h("span", { class: "option blank" }))),
      about());
    return;
  }
  const key = `${now.id} ${now.turn} ${now.step}`;
  if (key === drawn) return;
  const views = {
    question: [now.question?.options.length ? "watch" : "solo", drawQuestion], faces: ["watch", drawFaces],
    videos: ["watch results", drawVideos], over: [now.found ? "watch" : "solo", drawEnd], retry: ["solo", drawRetry],
  };
  const [layout, view] = views[now.step];
  show(key, layout, ...view());
  scrollTo({ top: 0 });
  if (matchMedia("(pointer: fine)").matches) $("panel").querySelector(".say input")?.focus({ preventScroll: true });
}

function drawStart(message = "", clue = "", knows = false) {
  drawn = "";
  const clueBox = h("textarea", {
    maxLength: 500, required: true, value: clue, "aria-label": "What happened, or what was said?",
    placeholder: "A man waves from a boat, then falls in",
    onkeydown: (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        clueBox.form.requestSubmit();
      }
    },
  });
  const known = h("input", { type: "checkbox", checked: knows });
  const start = (event) => {
    event.preventDefault();
    const text = clueBox.value.trim();
    if (!text) return clueBox.focus();
    $("panel").classList.add("waiting");
    follow(async () => {
      const state = await call("/api/games", { clue: text, knows: known.checked, reader: chosenReader() });
      history.pushState(null, "", `/?game=${state.id}`);
      return state;
    });
  };
  const example = (text) => h("button", {
    class: "option", type: "button", onclick: () => { clueBox.value = text; clueBox.focus(); },
  }, text);
  show("start", "solo start",
    screen(h("form", { onsubmit: start },
      h("h1", {}, "What was that video?"),
      h("p", {}, "Describe the bit you remember. A few quick questions later, I'll show you five videos."),
      clueBox,
      h("div", { class: "ends" },
        h("label", { class: "switch" }, known, "I know someone in it"),
        h("button", { class: "strong" }, "Find it")))),
    problem(message),
    !clue && h("div", { class: "options" }, ...EXAMPLES.map(example)));
}

/** The bar reaches the end when it's ready to show videos. */
function progress() {
  const done = h("i");
  requestAnimationFrame(() => { done.style.width = `${Math.round(now.progress * 100)}%`; });
  return h("div", { class: "scrub", role: "progressbar", "aria-label": "How close I am", "aria-valuenow": Math.round(now.progress * 100) }, done);
}

function drawQuestion() {
  const { text, type, options } = now.question;
  const typed = h("input", {
    maxLength: 200, autocomplete: "off", "aria-label": "Your answer",
    placeholder: { typed: "Type it here", "pick any": "In your words, or tick any" }[type] ?? "In your own words, or tap one",
  });
  const boxes = type === "pick any" ? options.map((o) => h("input", { type: "checkbox", value: o })) : [];
  const hint = h("p", { hidden: true, role: "status" }, options.length ? "Type something first, or choose one." : "Type something first, or skip.");
  const answer = (picks) => send("answer", { picks, typed: typed.value.trim() });
  const submit = (event) => {
    event.preventDefault();
    const picks = boxes.filter((b) => b.checked).map((b) => b.value);
    if (typed.value.trim() || picks.length) return answer(picks);
    hint.hidden = false;
    typed.focus();
  };
  const choices = boxes.length
    ? boxes.map((box) => h("label", { class: "option" }, box, box.value))
    : options.map((o) => h("button", { class: "option", type: "button", onclick: () => answer([o]) }, o));

  const button = (text, action) => h("button", { class: "plain", type: "button", onclick: action }, text);
  return [h("form", { onsubmit: submit },
    screen(
      h("p", {}, `Question ${now.asked + 1}${now.round > 1 ? `, round ${now.round} of 5` : ""}`),
      h("div", { class: "ask" }, h("h1", {}, text)),
      hint,
      h("div", { class: "say" }, typed, h("button", { class: "strong" }, "Send")),
      progress()),
    choices.length ? h("div", { class: "options", role: "group", "aria-label": boxes.length ? "Tick any that fit, then send" : "Or choose the closest" }, ...choices) : null,
    h("div", { class: "ends" },
      startAgain(),
      button(choices.length ? "Not sure" : "Skip", () => send("answer", { picks: ["Not sure"] })),
      now.can_show && button("Show me the videos", () => send("show"))),
    about())];
}

function drawFaces() {
  return [
    screen(h("div", { class: "ask" }, h("h1", {}, "Do you see them here?"), h("p", {}, "Pick the person in your video."))),
    h("div", { class: "faces" }, ...now.faces.map((person, n) => {
      const initial = () => h("span", { class: "initial" }, person.name.slice(0, 1).toUpperCase());
      // YouTube refuses these pictures when it's told which site is asking.
      const picture = person.picture
        ? h("img", { alt: "", referrerPolicy: "no-referrer", onerror: (e) => e.target.replaceWith(initial()), src: person.picture })
        : initial();
      return h("button", { class: "face", type: "button", onclick: () => send("face", { value: n }) }, picture, person.name);
    })),
    h("div", { class: "ends" }, startAgain(),
      h("button", { class: "plain", type: "button", onclick: () => send("none") }, "None of them")),
    about(),
  ];
}

/** The best guess is large, with the others beside it. */
function drawVideos() {
  const card = (video, large) => h("article", { class: "card" },
    h("button", { class: "shot", type: "button", "aria-label": `Play ${video.title}`, onclick: () => play(video) },
      h("img", { src: large ? `https://i.ytimg.com/vi/${encodeURIComponent(video.id)}/hqdefault.jpg` : video.picture, alt: "" }), h("span", {}, video.length)),
    h("div", { class: "words" },
      h("h2", { title: video.title }, video.title),
      h("p", { class: "soft" }, `${video.channel}, ${video.year}`),
      h("p", { class: "why", title: video.reason }, video.reason),
      h("div", { class: "do" },
        h("button", { class: "red", type: "button", onclick: () => send("accept", { value: video.id }) }, "This is it"),
        h("button", { class: "plain", type: "button", onclick: () => send("close", { value: video.id }) }, "Nearly"))));
  const [best, ...others] = now.shown;
  return [
    h("div", { class: "top" }, h("h1", {}, "Is it one of these?"),
      h("div", { class: "ends" }, startAgain(),
        h("button", { class: "plain", type: "button", onclick: () => send("wrong kind") }, "Wrong kind of video"),
        h("button", { class: "plain", type: "button", onclick: () => send("none") }, "None of these")),
      ...notes()),
    best && card(best, true),
    h("div", { class: "others" }, ...others.map((video) => card(video))),
  ];
}

function drawEnd() {
  const again = h("button", { class: "strong", type: "button", onclick: () => leave() }, "Look for another video");
  if (!now.found) {
    return [screen(
      h("div", { class: "ask" }, h("h1", {}, "I couldn't find it"),
        h("p", {}, "Try again with a different detail: exact words, a place, or who was in it.")),
      h("div", {}, again))];
  }
  return [
    film(now.found),
    screen(h("div", { class: "ask" }, h("h1", {}, "Found it"), h("p", {}, `It took ${count(now.asked, "question")}.`)), h("div", {}, again)),
    h("div", { class: "about" }, h("h2", {}, now.found.title), h("p", { class: "soft" }, `${now.found.channel}, ${now.found.year}`)),
  ];
}

function drawRetry() {
  return [
    screen(h("div", { class: "ask" }, h("h1", {}, "Something went wrong"), h("p", {}, now.problem), h("p", {}, "Your answers are safe.")),
      h("div", {}, h("button", { class: "strong", type: "button", onclick: () => send("retry") }, "Try again"))),
    h("div", { class: "ends" }, startAgain()),
  ];
}

// The player

const film = (video) => h("iframe", {
  class: "film", title: video.title, src: `https://www.youtube.com/embed/${encodeURIComponent(video.id)}`,
  allow: "autoplay; encrypted-media; fullscreen; picture-in-picture",
});

function play(video) {
  const box = $("player");
  const ready = now && !now.busy && now.step === "videos";
  box.replaceChildren(film(video), h("h2", { id: "player-title" }, video.title), h("div", { class: "ends" },
    ready && h("button", { class: "red", type: "button", onclick: () => { box.close(); send("accept", { value: video.id }); } }, "This is it"),
    h("button", { class: "plain", type: "button", autofocus: true, onclick: () => box.close() }, "Keep looking")));
  box.showModal();
}
$("player").addEventListener("close", () => $("player").replaceChildren()); // stops the sound
$("player").addEventListener("click", (event) => event.target === $("player") && $("player").close());

// Settings

const chosenReader = () => $("readers").querySelector(":checked")?.value ?? "";

function pickReader(id) {
  const radio = $("readers").querySelector(`[value="${CSS.escape(id)}"]`);
  if (radio) radio.checked = true;
}

async function drawReaders() {
  const { readers, reader } = await call("/api/setup");
  const change = (event) => {
    localStorage.setItem("reader", event.target.value);
    if (now?.id) call(`/api/games/${now.id}/reader`, { reader: event.target.value }).catch(() => {});
  };
  $("readers").append(...readers.map(({ id, name, ready }) => h("label", { class: ready ? "" : "soft" },
    h("input", { type: "radio", name: "reader", value: id, disabled: !ready, onchange: change }),
    ready ? name : `${name} (add GROQ_API_KEY to .env)`)),
    h("p", {}, "If one stops working or runs out, the next takes over by itself."));
  const saved = localStorage.getItem("reader");
  pickReader(reader);
  if (readers.some((r) => r.ready && r.id === saved)) pickReader(saved);
}

$("theme").addEventListener("click", () => {
  const theme = document.documentElement.dataset.theme === "dark" ? "light" : "dark";
  document.documentElement.dataset.theme = theme;
  localStorage.setItem("theme", theme);
});
document.addEventListener("click", (event) => {
  if (!$("menu").contains(event.target)) $("menu").open = false;
});

function open() {
  const id = new URLSearchParams(location.search).get("game");
  if ($("player").open) $("player").close();
  drawn = "";
  if (id) follow(() => call(`/api/games/${encodeURIComponent(id)}`));
  else {
    polling++;
    now = null;
    drawStart();
  }
}
addEventListener("popstate", open);
await drawReaders().catch(() => {});
open();
