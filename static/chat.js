"use strict";

const $ = (id) => document.getElementById(id);
const ME = document.body.dataset.username;
const TYPING_SEND_EVERY = 2000;
const TYPING_HIDE_AFTER = 4000;
const GROUP_WITHIN = 5 * 60 * 1000;
const CLOSE_SIGNED_OUT = 4401;

const scroller = $("scroller");
const list = $("messages");
const draft = $("draft");

const rooms = new Map();
for (const link of document.querySelectorAll(".room-list a")) {
  const { slug, name, flag } = link.dataset;
  rooms.set(slug, { name, flag, link, unread: 0, online: 0, draft: "" });
}

let socket = null;
let retryDelay = 1000;
let retryTimer = null;
let view = null; // the room on screen; replaced each time a room is opened
const pending = new Map(); // messages sent but not yet confirmed by the server
let nextClientId = 1;

// ---------- Connection ----------

function isOnline() {
  return socket?.readyState === WebSocket.OPEN;
}

function send(type, fields = {}) {
  if (isOnline()) socket.send(JSON.stringify({ type, ...fields }));
}

function connect() {
  clearTimeout(retryTimer);
  const scheme = location.protocol === "https:" ? "wss" : "ws";
  const current = new WebSocket(`${scheme}://${location.host}/ws`);
  socket = current;

  current.onopen = () => send("join", { room: view.slug });
  current.onmessage = ({ data }) => {
    if (socket !== current) return;
    const event = JSON.parse(data);
    handlers[event.type]?.(event);
  };
  current.onclose = ({ code }) => {
    if (socket !== current) return;
    if (code === CLOSE_SIGNED_OUT) {
      location.href = "/login";
      return;
    }
    view.synced = false;
    showConnection("Connection lost. Reconnecting…");
    updateSendButton();
    // Wait longer after each failure, with some randomness so that everyone
    // doesn't reconnect in the same instant after a restart.
    retryTimer = setTimeout(connect, retryDelay * (0.75 + Math.random() / 2));
    retryDelay = Math.min(retryDelay * 2, 15000);
  };
}

function showConnection(text) {
  $("connection").textContent = text;
  $("connection").hidden = !text;
}

// Don't sit out a long wait if the network has just come back.
window.addEventListener("online", () => {
  if (socket.readyState === WebSocket.CLOSED) connect();
});

const handlers = {
  welcome({ unread, online }) {
    retryDelay = 1000;
    showConnection("");
    for (const [slug, room] of rooms) room.unread = unread[slug] ?? 0;
    view.readId = 0; // the last "read" may have been lost with the old connection
    showOnline(online);
    showUnread();
    updateSendButton();
  },

  joined({ room }) {
    if (room === view.slug) catchUp(view);
  },

  message({ message, client_id }) {
    if (client_id !== undefined) pending.delete(client_id);
    if (message.room !== view.slug) {
      if (message.username !== ME) handlers.unread(message);
      return;
    }
    if (view.synced) view.syncedId = Math.max(view.syncedId, message.id);
    stopTyping(message.username);
    addMessages(view, [message]);
    if (document.hidden && message.username !== ME) handlers.unread(message);
    markRead();
  },

  unread({ room }) {
    rooms.get(room).unread += 1;
    showUnread();
  },

  read({ room, unread }) {
    rooms.get(room).unread = unread;
    showUnread();
  },

  presence({ online }) {
    showOnline(online);
  },

  typing({ room, username }) {
    if (room !== view.slug) return;
    clearTimeout(view.typing.get(username));
    view.typing.set(username, setTimeout(stopTyping, TYPING_HIDE_AFTER, username));
    showTyping();
  },

  error({ error, client_id }) {
    const failed = pending.get(client_id);
    pending.delete(client_id);
    if (failed) returnToDraft(failed);
    showNote(error);
  },
};

// ---------- Opening rooms and loading history ----------

function openRoom(slug) {
  if (view) {
    rooms.get(view.slug).draft = draft.value;
    view.typing.forEach(clearTimeout);
  }
  view = {
    slug,
    messages: [],
    ids: new Set(),
    typing: new Map(), // username -> timer that hides them
    hasOlder: false,
    loadingOlder: false,
    synced: false, // true once nothing can be missing between history and live
    syncedId: 0, // everything up to this id has been loaded
    readId: 0,
    loaded: null,
  };

  const room = rooms.get(slug);
  for (const [other, { link }] of rooms) {
    if (other === slug) link.setAttribute("aria-current", "page");
    else link.removeAttribute("aria-current");
  }
  $("room-flag").textContent = room.flag;
  $("room-name").textContent = room.name;
  draft.placeholder = `Message ${room.name}`;
  draft.value = room.draft;
  resizeDraft();
  showNote("");
  showTyping();
  showCounts();
  $("jump").hidden = true;
  list.replaceChildren();
  showPlaceholder("Loading messages…");

  send("join", { room: slug });
  view.loaded = loadLatest(view);
}

async function fetchMessages(slug, query = "") {
  const response = await fetch(`/api/rooms/${slug}/messages${query}`);
  if (response.status === 401) location.href = "/login";
  if (!response.ok) throw new Error(`History request failed: ${response.status}`);
  return response.json();
}

async function loadLatest(target) {
  try {
    const page = await fetchMessages(target.slug);
    if (target !== view) return true;
    target.hasOlder = page.has_more;
    target.syncedId = page.messages.at(-1)?.id ?? 0;
    addMessages(target, page.messages);
    scrollToEnd();
    showPlaceholder(target.messages.length ? "" : "No messages yet. Kick things off.");
    markRead();
    loadOlder();
    return true;
  } catch {
    if (target === view) showPlaceholder("Couldn't load messages. Trying again…");
    return false;
  }
}

// Fetch anything sent between loading history and live delivery starting, or
// while the connection was down.
async function catchUp(target) {
  target.synced = false;
  if (!(await target.loaded)) {
    target.loaded = loadLatest(target);
    if (!(await target.loaded)) return retryFromScratch(target);
  }
  try {
    let page;
    do {
      page = await fetchMessages(target.slug, `?after=${target.syncedId}`);
      if (target !== view) return;
      target.syncedId = page.messages.at(-1)?.id ?? target.syncedId;
      addMessages(target, page.messages);
    } while (page.has_more);
  } catch {
    return retryFromScratch(target);
  }
  target.syncedId = Math.max(target.syncedId, target.messages.at(-1)?.id ?? 0);
  target.synced = true;
  recoverUnsent(target);
  markRead();
}

function retryFromScratch(target) {
  if (target === view) socket.close(); // reconnects after a pause, then catches up
}

async function loadOlder() {
  const target = view;
  if (!target.hasOlder || target.loadingOlder || scroller.scrollTop > 150) return;
  target.loadingOlder = true;
  try {
    const page = await fetchMessages(target.slug, `?before=${target.messages[0].id}`);
    if (target !== view) return;
    target.hasOlder = page.has_more;
    addMessages(target, page.messages);
  } catch {
    return; // scrolling up again retries
  } finally {
    target.loadingOlder = false;
  }
  loadOlder(); // in case the screen still isn't full
}

// ---------- Showing messages ----------

function addMessages(target, incoming) {
  const fresh = incoming.filter(({ id }) => !target.ids.has(id));
  if (!fresh.length) return;
  const lastId = target.messages.at(-1)?.id ?? 0;
  const wasAtEnd = isAtEnd();
  const distanceFromEnd = scroller.scrollHeight - scroller.scrollTop;
  fresh.forEach(({ id }) => target.ids.add(id));
  target.messages.push(...fresh);
  showPlaceholder("");

  if (fresh[0].id > lastId) {
    let previous = target.messages.at(-fresh.length - 1);
    for (const message of fresh) {
      list.append(...messageNodes(message, previous));
      previous = message;
    }
    if (wasAtEnd || fresh.some(({ username }) => username === ME)) scrollToEnd();
    else $("jump").hidden = false;
  } else {
    // Older messages: redraw in order and keep the reader where they were.
    target.messages.sort((a, b) => a.id - b.id);
    list.replaceChildren(
      ...target.messages.flatMap((message, i) => messageNodes(message, target.messages[i - 1])),
    );
    scroller.scrollTop = scroller.scrollHeight - distanceFromEnd;
  }
}

const dayFormat = new Intl.DateTimeFormat(undefined, { weekday: "long", day: "numeric", month: "long" });
const timeFormat = new Intl.DateTimeFormat(undefined, { hour: "numeric", minute: "2-digit" });

// People's text only ever goes in through textContent, so it can't become HTML.
function element(tag, className, text) {
  const node = document.createElement(tag);
  node.className = className;
  if (text !== undefined) node.textContent = text;
  return node;
}

function messageNodes(message, previous) {
  const nodes = [];
  const sent = new Date(message.created_at);
  const previousSent = previous && new Date(previous.created_at);
  const newDay = sent.toDateString() !== previousSent?.toDateString();
  if (newDay) nodes.push(element("li", "day", dayFormat.format(sent)));

  const grouped = !newDay && previous.username === message.username && sent - previousSent < GROUP_WITHIN;
  const item = element("li", grouped ? "message grouped" : "message");
  if (message.username === ME) item.classList.add("mine");
  if (!grouped) {
    const avatar = element("span", "avatar", message.username[0].toUpperCase());
    avatar.style.setProperty("--hue", hueFor(message.username));
    avatar.ariaHidden = "true";
    const time = element("time", "", timeFormat.format(sent));
    time.dateTime = message.created_at;
    const heading = element("p", "message-heading");
    heading.append(element("span", "author", message.username), time);
    item.append(avatar, heading);
  }
  item.append(element("p", "body", message.body));
  nodes.push(item);
  return nodes;
}

function hueFor(username) {
  let hash = 0;
  for (const character of username) hash = (hash * 31 + character.charCodeAt(0)) % 360;
  return hash;
}

function isAtEnd() {
  return scroller.scrollHeight - scroller.scrollTop - scroller.clientHeight < 80;
}

let followingEnd = true; // whether the reader is at the newest message

function scrollToEnd() {
  followingEnd = true;
  scroller.scrollTop = scroller.scrollHeight;
  $("jump").hidden = true;
}

function showPlaceholder(text) {
  $("placeholder").textContent = text;
  $("placeholder").hidden = !text;
}

scroller.addEventListener("scroll", () => {
  // Resizing also fires scroll events; those aren't the reader moving.
  if (scrollerSize() === observedSize) followingEnd = isAtEnd();
  if (followingEnd) $("jump").hidden = true;
  loadOlder();
});
// Keep the newest message in view when a notice, a tall draft or a phone
// keyboard makes the message area smaller.
let observedSize = "";
const scrollerSize = () => `${scroller.clientWidth}x${scroller.clientHeight}`;
new ResizeObserver(() => {
  observedSize = scrollerSize();
  if (followingEnd) scrollToEnd();
}).observe(scroller);
$("jump").addEventListener("click", scrollToEnd);

// ---------- Unread, online and typing ----------

function showUnread() {
  let total = 0;
  for (const { link, unread } of rooms.values()) {
    total += unread;
    link.querySelector(".badge").hidden = !unread;
    link.querySelector(".badge-count").textContent = unread < 100 ? unread : "99+";
  }
  document.title = `${total ? `(${total}) ` : ""}${rooms.get(view.slug).name} · Football Frenzy`;
}

function showOnline(online) {
  for (const [slug, room] of rooms) room.online = online[slug] ?? 0;
  showCounts();
}

function showCounts() {
  for (const { link, online } of rooms.values()) {
    link.querySelector(".room-online").textContent = `${online} online`;
  }
  $("room-online").textContent = `${rooms.get(view.slug).online} online`;
}

let readTimer = null;
function markRead() {
  clearTimeout(readTimer);
  readTimer = setTimeout(() => {
    const lastId = view.messages.at(-1)?.id ?? 0;
    if (document.hidden || !isOnline() || lastId <= view.readId) return;
    view.readId = lastId;
    send("read", { room: view.slug, message_id: lastId });
  }, 300);
}
document.addEventListener("visibilitychange", markRead);

function stopTyping(username) {
  clearTimeout(view.typing.get(username));
  if (view.typing.delete(username)) showTyping();
}

function showTyping() {
  const names = [...view.typing.keys()];
  let text = "";
  if (names.length === 1) text = `${names[0]} is typing…`;
  else if (names.length === 2) text = `${names[0]} and ${names[1]} are typing…`;
  else if (names.length > 2) text = "Several people are typing…";
  $("typing").textContent = text;
}

// ---------- Writing messages ----------

function updateSendButton() {
  $("send").disabled = !isOnline() || !draft.value.trim();
}

function resizeDraft() {
  draft.style.height = "auto";
  draft.style.height = `${draft.scrollHeight + 2}px`;
  updateSendButton();
}

function showNote(text) {
  $("note").textContent = text;
}

function returnToDraft({ room, body }) {
  if (room !== view.slug) {
    const other = rooms.get(room);
    other.draft = other.draft ? `${body}\n${other.draft}` : body;
    return;
  }
  draft.value = draft.value ? `${body}\n${draft.value}` : body;
  resizeDraft();
}

// After reconnecting, find out whether messages sent just before the drop were
// saved. Any that weren't go back into the message box.
function recoverUnsent(target) {
  for (const [id, sent] of pending) {
    if (sent.socket === socket || sent.room !== target.slug) continue;
    pending.delete(id);
    const saved = target.messages.some(
      (message) => message.id > sent.afterId && message.username === ME && message.body === sent.body,
    );
    if (!saved) {
      returnToDraft(sent);
      showNote("Your last message wasn't sent. Press Send to try again.");
    }
  }
}

let lastTypingSent = 0;
draft.addEventListener("input", () => {
  resizeDraft();
  const left = draft.maxLength - draft.value.length;
  showNote(left <= 200 ? `${left} characters left` : "");
  if (draft.value.trim() && Date.now() - lastTypingSent > TYPING_SEND_EVERY) {
    lastTypingSent = Date.now();
    send("typing");
  }
});

draft.addEventListener("keydown", (event) => {
  // isComposing: Enter is confirming a character in a Japanese or Chinese keyboard.
  if (event.key === "Enter" && !event.shiftKey && !event.isComposing) {
    event.preventDefault();
    $("composer").requestSubmit();
  }
});

$("composer").addEventListener("submit", (event) => {
  event.preventDefault();
  const body = draft.value.trim();
  if (!body || !isOnline()) return;
  const id = nextClientId++;
  const afterId = view.messages.at(-1)?.id ?? 0;
  pending.set(id, { room: view.slug, body, afterId, socket });
  send("message", { room: view.slug, body, client_id: id });
  draft.value = "";
  lastTypingSent = 0;
  resizeDraft();
  showNote("");
  draft.focus();
});

// ---------- Moving between rooms ----------

function setMenu(open) {
  document.body.classList.toggle("menu-open", open);
  $("menu-button").setAttribute("aria-expanded", open);
}

$("menu-button").addEventListener("click", () => {
  setMenu(true);
  rooms.get(view.slug).link.focus();
});
$("backdrop").addEventListener("click", () => setMenu(false));
document.addEventListener("keydown", (event) => {
  if (event.key === "Escape" && document.body.classList.contains("menu-open")) {
    setMenu(false);
    $("menu-button").focus();
  }
});

for (const [slug, { link }] of rooms) {
  link.addEventListener("click", (event) => {
    if (event.metaKey || event.ctrlKey || event.shiftKey) return; // open in a new tab
    event.preventDefault();
    setMenu(false);
    if (slug === view.slug) return;
    history.pushState(null, "", link.href);
    openRoom(slug);
    showUnread();
    if (matchMedia("(hover: hover)").matches) draft.focus(); // no surprise phone keyboard
  });
}

window.addEventListener("popstate", () => {
  openRoom(location.pathname.split("/").pop());
  showUnread();
});

openRoom(document.body.dataset.room);
connect();
