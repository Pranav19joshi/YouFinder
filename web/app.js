// Draws the game. app.py decides everything: this file shows its state and sends back what was pressed.

const $ = (id) => document.getElementById(id);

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
      if (e.status === 404) return leave("That game has ended. Start a new one.");
      if (e.status) ask = now?.id ? () => call(`/api/games/${now.id}`) : ask;
      show("offline", "middle", problem("I can't reach the app. Check that its window is still open. I'll keep trying."));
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

/** layout: "middle" for a short message, "wide" for videos, or nothing. */
function show(key, layout, ...children) {
  if (key === drawn) return;
  drawn = key;
  $("panel").className = layout;
  $("panel").replaceChildren(...children.filter(Boolean));
}

const problem = (text) => text && h("p", { class: "note problem", role: "alert" }, text);
const notes = () => now.notes.map((note) => h("p", { class: "note" }, note));
const startAgain = () => h("button", { class: "link", type: "button", onclick: () => leave() }, "Start again");
const count = (n, word) => `${n} ${word}${n === 1 ? "" : "s"}`;

function draw() {
  if (now.step === "failed") return drawStart(now.problem, now.clue, now.knows);
  if (now.reader) pickReader(now.reader);
  if (now.busy) {
    if (Date.now() - sentAt < 700 && drawn && drawn !== "start") return; // quick answers shouldn't flicker
    show(`busy ${now.status}`, "middle",
      h("h1", {}, `${now.status}...`),
      h("div", { class: "scrub looping" }, h("i")),
      h("p", { class: "soft" }, now.status.startsWith("Reading about")
        ? "This is the slow part. It can take a minute the first time." : `“${now.clue}”`));
    return;
  }
  const key = `${now.id} ${now.turn} ${now.step}`;
  if (key === drawn) return;
  const views = {
    question: ["", drawQuestion], faces: ["", drawFaces], videos: ["wide", drawVideos],
    over: ["", drawEnd], retry: ["middle", drawRetry],
  };
  const [layout, view] = views[now.step];
  show(key, layout, ...view());
  scrollTo({ top: 0 });
  if (matchMedia("(pointer: fine)").matches) $("panel").querySelector(".say input")?.focus({ preventScroll: true });
}

function drawStart(message = "", clue = "", knows = false) {
  drawn = "";
  const about = h("textarea", {
    maxLength: 500, required: true, value: clue, "aria-label": "What happened, or what was said?",
    placeholder: "A man waves from a boat, then falls in",
    onkeydown: (event) => {
      if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
        event.preventDefault();
        about.form.requestSubmit();
      }
    },
  });
  const known = h("input", { type: "checkbox", checked: knows });
  const start = (event) => {
    event.preventDefault();
    const text = about.value.trim();
    if (!text) return about.focus();
    $("panel").classList.add("waiting");
    follow(async () => {
      const state = await call("/api/games", { clue: text, knows: known.checked, reader: chosenReader() });
      history.pushState(null, "", `/?game=${state.id}`);
      return state;
    });
  };
  show("start", "middle",
    h("h1", {}, "What was that video?"),
    h("p", { class: "soft" }, "Describe the bit you remember. A few quick questions later, I'll show you five videos."),
    problem(message),
    h("form", { onsubmit: start },
      h("div", { class: "compose" }, about, h("div", {},
        h("label", { class: "switch" }, known, "I know someone in it"),
        h("button", { class: "red" }, "Find it")))));
}

/** The red bar reaches the end when it's ready to show videos. */
function progress() {
  const done = h("i");
  requestAnimationFrame(() => { done.style.width = `${Math.round(now.progress * 100)}%`; });
  return h("div", {},
    h("p", { class: "soft" }, `Question ${now.asked + 1}${now.round > 1 ? `, round ${now.round} of 5` : ""}`),
    h("div", { class: "scrub", role: "progressbar", "aria-label": "How close I am", "aria-valuenow": Math.round(now.progress * 100) }, done));
}

function drawQuestion() {
  const { text, type, options } = now.question;
  const typed = h("input", {
    maxLength: 200, autocomplete: "off", "aria-label": "Your answer",
    placeholder: type === "typed" ? "Type it here" : "Say it in your own words",
  });
  const boxes = type === "pick any" ? options.map((o) => h("input", { type: "checkbox", value: o })) : [];
  const hint = h("p", { class: "soft", hidden: true, role: "status" }, "Type something first, or choose below.");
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

  return [
    ...notes(),
    progress(),
    h("h1", {}, text),
    h("form", { onsubmit: submit },
      h("div", { class: "say" }, typed, h("button", { class: "red" }, "Send")),
      hint,
      choices.length ? h("p", { class: "soft" }, boxes.length ? "Or tick any that fit, then send" : "Or tap the closest one") : null,
      choices.length ? h("div", { class: "options" }, ...choices) : null),
    h("div", { class: "ends" }, startAgain(),
      h("div", { class: "ends" },
        now.can_show && h("button", { class: "plain", type: "button", onclick: () => send("show") }, "Show me the videos"),
        h("button", { class: "plain", type: "button", onclick: () => send("answer", { picks: ["Not sure"] }) }, choices.length ? "Not sure" : "Skip"))),
  ];
}

function drawFaces() {
  return [
    ...notes(),
    h("h1", {}, "Do you see them here?"),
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
  ];
}

function drawVideos() {
  const card = (video) => h("article", { class: "card" },
    h("button", { class: "shot", type: "button", "aria-label": `Play ${video.title}`, onclick: () => play(video) },
      h("img", { src: video.picture, alt: "" }), h("span", {}, video.length)),
    h("h2", {}, video.title),
    h("p", { class: "soft" }, `${video.channel}, ${video.year}`),
    h("p", {}, video.reason),
    h("div", { class: "do" },
      h("button", { class: "red", type: "button", onclick: () => send("accept", { value: video.id }) }, "This is it"),
      h("button", { class: "plain", type: "button", onclick: () => send("close", { value: video.id }) }, "Nearly")));
  return [
    ...notes(),
    h("div", { class: "ends" }, h("h1", {}, "Is it one of these?"),
      h("div", { class: "ends" }, startAgain(), h("button", { class: "plain", type: "button", onclick: () => send("none") }, "None of these"))),
    h("div", { class: "results" }, ...now.shown.map(card), h("div", { class: "none" },
      h("h2", {}, "Not here?"),
      h("button", { class: "plain", type: "button", onclick: () => send("none") }, "None of these"),
      h("button", { class: "plain", type: "button", onclick: () => send("wrong kind") }, "These are the wrong kind of video"))),
  ];
}

function drawEnd() {
  const again = h("button", { class: "red", type: "button", onclick: () => leave() }, "Look for another video");
  if (!now.found) {
    return [
      h("h1", {}, "I couldn't find it"),
      h("p", {}, "Try again with a different detail: exact words, a place, or who was in it."),
      again,
    ];
  }
  return [
    h("h1", {}, "Found it"),
    film(now.found),
    h("div", {}, h("h2", {}, now.found.title),
      h("p", { class: "soft" }, `${now.found.channel}, ${now.found.year}. It took ${count(now.asked, "question")}.`)),
    h("div", {}, again),
  ];
}

function drawRetry() {
  return [
    h("h1", {}, "Something went wrong"),
    problem(now.problem),
    h("p", {}, "Your answers are safe."),
    h("button", { class: "red", type: "button", onclick: () => send("retry") }, "Try again"),
    startAgain(),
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
