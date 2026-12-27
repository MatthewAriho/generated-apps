import { social, type ClubData, type FeedItem, type FriendshipData, type NotificationData, type SocialUser } from "../api";
import { getUsername } from "../auth";
import { $, ACT, ago, button, closeLayer, confirmSheet, empty, esc, facts, failed, header, icon, loading, openSheet, plural, press, problem, setView, snack, when } from "../family";
import { cover, SHELVES } from "../components/Book";

type Tab = "feed" | "friends" | "clubs" | "news";
let tab: Tab = "feed";
let friends: FriendshipData[] = [], requests: FriendshipData[] = [], clubs: ClubData[] = [], unread = 0;

export function drawSocial(): void {
  setView(`${header("Social")}<div class="band"><div class="tabs" role="group" aria-label="Show">${
    ([["feed", "Feed"], ["friends", "Friends"], ["clubs", "Clubs"], ["news", "News"]] as [Tab, string][]).map(([v, t]) =>
      `<button type="button" data-act="social-tab" data-v="${v}" aria-pressed="${v === tab}"${v === "news" ? ' id="news-tab"' : ""}>${t}</button>`).join("")}</div></div>
    <main class="body" id="body"><div id="social" style="min-height:100%"></div></main>`);
  load();
  social.unreadCount().then(({ count }) => { unread = count; badge(); }).catch(() => {});
}
function badge(): void { const el = $("#news-tab"); if (el) el.textContent = unread ? `News (${unread})` : "News"; }
ACT["social-tab"] = (el) => { tab = el.dataset.v as Tab; press(el); load(); };

const DRAW: Record<Tab, () => Promise<string>> = { feed, friends: people, clubs: clubList, news };
async function load(quiet = false): Promise<void> {
  const now = tab;
  if (!quiet) $("#social")!.innerHTML = loading();
  let html: string;
  try { html = await DRAW[now](); } catch (e) { html = failed(e, "social-again"); }
  if (now === tab && $("#social")) $("#social")!.innerHTML = html;
}
ACT["social-again"] = () => load();
/** Do it, say so, and show how things stand now. */
async function act(work: () => Promise<unknown>, said: string): Promise<void> {
  try { await work(); snack(said); load(true); } catch (e) { problem(e); }
}

const face = (u: SocialUser) => `<span class="face" aria-hidden="true">${esc(u.username.charAt(0).toUpperCase())}</span>`;
const small = (text: string, action: string, data = "", quiet = false) =>
  `<button type="button" class="small${quiet ? " quiet" : ""}" data-act="${action}" ${data}>${text}</button>`;

// ── Feed ────────────────────────────────────────────────────────────────────
async function feed(): Promise<string> {
  const items = await social.feed();
  if (!items.length) return empty("Quiet in here", "When friends finish a book or share a passage, you’ll see it here.", button("Find friends", "social-friends"));
  return `<div class="list">${items.map((i: FeedItem) => `<div class="item" style="align-items:flex-start">${face(i.user)}<div>
    <b>${esc(i.user.username)} ${i.type === "book_finished" ? "finished" : "highlighted"} ${esc(i.book_title ?? "a book")}</b>
    ${i.text ? `<div class="hl"><q>${esc(i.text)}</q></div>` : ""}<p>${ago(i.timestamp)}</p></div></div>`).join("")}</div>`;
}
ACT["social-friends"] = () => $('[data-act="social-tab"][data-v="friends"]')!.click();

// ── Friends ─────────────────────────────────────────────────────────────────
async function people(): Promise<string> {
  [friends, requests] = await Promise.all([social.friends(), social.friendRequests()]);
  return `<div class="pad btns" style="margin-top:12px">${button("Add a friend", "find-friend")}</div>
    ${requests.length ? `<h2 class="title">Want to be friends</h2><div class="list">${requests.map((r) => `<div class="item">${face(r.user)}<div><b>${esc(r.user.username)}</b></div>
      ${small("Decline", "decline", `data-id="${r.id}"`, true)}${small("Accept", "accept", `data-id="${r.id}"`)}</div>`).join("")}</div>` : ""}
    ${friends.length ? `<h2 class="title">Friends</h2><div class="list">${friends.map((f) =>
      `<button type="button" class="item" data-act="friend" data-id="${f.id}">${face(f.user)}<div><b>${esc(f.user.username)}</b></div>${icon("chev", 16)}</button>`).join("")}</div>`
      : '<p class="pad muted" style="margin-top:20px">No friends added yet.</p>'}`;
}
ACT.accept = (el) => act(() => social.acceptFriend(Number(el.dataset.id)), "You’re friends now");
ACT.decline = (el) => act(() => social.removeFriend(Number(el.dataset.id)), "Request declined");
ACT.friend = async (el) => {
  const f = friends.find((x) => x.id === Number(el.dataset.id))!;
  openSheet(f.user.username, `<div id="shelf">${loading()}</div><div class="btns">${button("Remove friend", "unfriend", "", `data-id="${f.id}"`)}</div>`);
  let html: string;
  try {
    const shelf = await social.viewFriendShelf(f.user.id);
    html = shelf.length ? `<div>${shelf.map((b: any) => `<div class="item">${cover({ ...b, id: b.book_id }, true)}<div><b>${esc(b.title)}</b><p>${esc(b.author ?? "")}</p>
      <p>${esc(facts(SHELVES.find(([v]) => v === b.status)?.[1], b.status === "reading" && `${Math.round(b.progress)}% read`))}</p></div></div>`).join("")}</div>`
      : '<p class="note">No books on their shelf yet.</p>';
  } catch (e) { html = `<p class="note bad">${esc((e as Error).message)}</p>`; }
  if ($("#shelf")) $("#shelf")!.innerHTML = html;
};
ACT.unfriend = (el) => {
  const f = friends.find((x) => x.id === Number(el.dataset.id))!;
  confirmSheet(`Remove ${f.user.username}?`, "You’ll stop seeing each other’s reading.", "Remove", () => act(() => social.removeFriend(f.id), `${f.user.username} removed`));
};
ACT["find-friend"] = () => {
  openSheet("Add a friend", `<form id="friend"><label class="field">Their username<input name="q" autocapitalize="none" autocomplete="off" minlength="2" required /></label>
    <div class="btns"><button class="btn main">Search</button></div></form><div id="people"></div>`);
  $<HTMLFormElement>("#friend")!.onsubmit = async (e) => {
    e.preventDefault();
    const q = String(new FormData(e.target as HTMLFormElement).get("q")).trim(), el = $("#people")!;
    try {
      const found = (await social.searchUsers(q)).filter((u) => u.username !== getUsername());
      el.innerHTML = found.length ? found.map((u) => `<div class="item">${face(u)}<div><b>${esc(u.username)}</b></div>${
        friends.some((f) => f.user.id === u.id) ? '<span class="muted">Friends</span>'
        : requests.some((r) => r.user.id === u.id) ? '<span class="muted">Asked you</span>'
        : small("Add", "ask-friend", `data-v="${esc(u.username)}"`)}</div>`).join("") : '<p class="note">Nobody here by that name.</p>';
    } catch (err) { el.innerHTML = `<p class="note bad">${esc((err as Error).message)}</p>`; }
  };
};
ACT["ask-friend"] = async (el) => {
  (el as HTMLButtonElement).disabled = true;
  try { await social.sendFriendRequest(el.dataset.v!); el.textContent = "Asked"; }
  catch (e) { el.outerHTML = `<span class="muted">${esc((e as Error).message)}</span>`; }
};

// ── Clubs ───────────────────────────────────────────────────────────────────
async function clubList(): Promise<string> {
  const [mine, others] = await Promise.all([social.clubs(), social.discoverClubs()]);
  clubs = mine;
  const ids = new Set(mine.map((c) => c.id)), rest = others.filter((c) => !ids.has(c.id));
  const about = (c: ClubData) => `<div><b>${esc(c.name)}</b><p>${esc(facts(plural(c.member_count, "member"), c.book_title && `reading ${c.book_title}`,
    c.target_date && `by ${when(c.target_date).toLocaleDateString("en", { day: "numeric", month: "short" })}`))}</p>${c.description ? `<p class="clamp">${esc(c.description)}</p>` : ""}</div>`;
  return `<div class="pad btns" style="margin-top:12px">${button("Start a club", "new-club")}</div>
    ${mine.length ? `<h2 class="title">Your clubs</h2><div class="list">${mine.map((c) => `<button type="button" class="item" data-act="club" data-id="${c.id}">${about(c)}${icon("chev", 16)}</button>`).join("")}</div>`
      : '<p class="pad muted" style="margin-top:20px">You’re not in a club yet.</p>'}
    ${rest.length ? `<h2 class="title">Clubs to join</h2><div class="list">${rest.map((c) => `<div class="item">${about(c)}${small("Join", "join", `data-id="${c.id}"`)}</div>`).join("")}</div>` : ""}`;
}
ACT.join = (el) => act(() => social.joinClub(Number(el.dataset.id)), "You’re in the club");
ACT["new-club"] = () => {
  openSheet("Start a club", `<form id="club"><label class="field">Name<input name="name" maxlength="200" required /></label>
    <label class="field">What it’s about<input name="about" placeholder="Optional" /></label><div class="btns"><button class="btn main">Start club</button></div><p class="note bad" role="alert"></p></form>`);
  const form = $<HTMLFormElement>("#club")!;
  form.onsubmit = async (e) => {
    e.preventDefault();
    const d = new FormData(form), name = String(d.get("name")).trim();
    if (!name) return;
    try {
      await social.createClub({ name, description: String(d.get("about")).trim() || undefined });
      await closeLayer();
      snack(`${name} started`);
      load(true);
    } catch (err) { $(".note", form)!.textContent = (err as Error).message; }
  };
};
const say = (label: string, act: string, data = "") =>
  `<form data-say="${act}" ${data}><label class="field">${label}<textarea name="body" rows="2" required></textarea></label><div class="btns"><button class="btn main">Send</button></div></form>`;

ACT.club = (el) => openClub(clubs.find((c) => c.id === Number(el.dataset.id))!);
async function openClub(c: ClubData): Promise<void> {
  openSheet(c.name, `${c.description ? `<p class="note">${esc(c.description)}</p>` : ""}<div id="talk">${loading()}</div>${say("Start a discussion", "topic", `data-id="${c.id}"`)}
    <section class="group"><div class="rows"><button type="button" class="row do" data-act="leave-club" data-id="${c.id}">Leave club</button>
    ${c.creator === getUsername() ? `<button type="button" class="row do" data-act="delete-club" data-id="${c.id}">Delete club</button>` : ""}</div></section>`);
  let html: string;
  try {
    const talk = await social.clubDiscussions(c.id);
    html = talk.length ? talk.map((d) => `<button type="button" class="item" data-act="topic" data-id="${d.id}" data-club="${c.id}" data-title="${esc(d.title)}"><div><b>${esc(d.title)}</b>
      ${d.body ? `<p>${esc(d.body)}</p>` : ""}<p>${esc(facts(d.user.username, ago(d.created_at), plural(d.reply_count, "reply", "replies")))}</p></div>${icon("chev", 16)}</button>`).join("")
      : '<p class="note">No discussions yet.</p>';
  } catch (e) { html = `<p class="note bad">${esc((e as Error).message)}</p>`; }
  if ($("#talk")) $("#talk")!.innerHTML = html;
}
ACT.topic = (el) => openTopic(Number(el.dataset.id), el.dataset.title!, Number(el.dataset.club));
async function openTopic(id: number, title: string, club: number): Promise<void> {
  openSheet(title, `<div id="replies">${loading()}</div>${say("Reply", "reply", `data-id="${id}" data-title="${esc(title)}" data-club="${club}"`)}
    <div class="btns">${button("All discussions", "club", "", `data-id="${club}"`)}</div>`);
  let html: string;
  try {
    const replies = await social.discussionReplies(id);
    html = replies.length ? replies.map((r) => `<div class="item" style="align-items:flex-start">${face(r.user)}<div><b>${esc(r.user.username)}</b><p style="color:var(--ink)">${esc(r.body)}</p><p>${ago(r.created_at)}</p></div></div>`).join("")
      : '<p class="note">No replies yet.</p>';
  } catch (e) { html = `<p class="note bad">${esc((e as Error).message)}</p>`; }
  if ($("#replies")) $("#replies")!.innerHTML = html;
}
document.addEventListener("submit", async (e) => {
  const form = (e.target as HTMLElement).closest<HTMLFormElement>("[data-say]");
  if (!form) return;
  e.preventDefault();
  const text = String(new FormData(form).get("body")).trim(), id = Number(form.dataset.id);
  if (!text) return;
  try {
    if (form.dataset.say === "topic") {
      // The first line names it; anything after is the rest of the message.
      const [first, ...more] = text.split("\n");
      await social.createDiscussion(id, first.slice(0, 500), more.join("\n").trim() || undefined);
      openClub(clubs.find((c) => c.id === id)!);
    } else {
      await social.addReply(id, text);
      openTopic(id, form.dataset.title!, Number(form.dataset.club));
    }
  } catch (err) { await closeLayer(); problem(err); }
});
ACT["leave-club"] = (el) => {
  const c = clubs.find((x) => x.id === Number(el.dataset.id))!;
  confirmSheet(`Leave ${c.name}?`, "You can join again later.", "Leave", () => act(() => social.leaveClub(c.id), `You left ${c.name}`));
};
ACT["delete-club"] = (el) => {
  const c = clubs.find((x) => x.id === Number(el.dataset.id))!;
  confirmSheet(`Delete ${c.name}?`, "Its discussions go too. There’s no way to undo this.", "Delete", () => act(() => social.deleteClub(c.id), `${c.name} deleted`));
};

// ── News ────────────────────────────────────────────────────────────────────
async function news(): Promise<string> {
  const items = await social.notifications();
  if (!items.length) return empty("No news", "Friend requests, club posts and comments show up here.");
  if (items.some((n) => !n.is_read)) social.markAllRead().then(() => { unread = 0; badge(); }).catch(() => {}); // seeing them is reading them
  return `<div class="list">${items.map((n: NotificationData) => `<div class="item"><div>${n.is_read ? `<p style="color:var(--ink)">${esc(n.message)}</p>` : `<b>${esc(n.message)}</b>`}<p>${ago(n.created_at)}</p></div></div>`).join("")}</div>`;
}
