const tg = window.Telegram && window.Telegram.WebApp ? window.Telegram.WebApp : null;
if (tg) {
  tg.ready();
  tg.expand();
}

const STATUS_LABELS = {
  looking: "Ищу команду",
  standin: "На замену",
  not_looking: "Занят в команде",
};

const state = {
  bootstrap: null,
  selectedGameId: null,
  espSubtab: "teams",
  playerView: "list",
  statusFilter: "",
  teamSearch: "",
  playerSearch: "",
  onlyOpenTeams: false,
  deckOrder: [],
  deckIdx: 0,
  lastOverview: null,
  adminData: null,
  confirmAction: null,
  esportsReqSeq: 0,
  searchTimer: null,
  toastTimer: null,
};

function haptic(kind = "light") {
  try {
    if (!tg || !tg.HapticFeedback) return;
    if (kind === "select") tg.HapticFeedback.selectionChanged();
    else if (kind === "success" || kind === "error" || kind === "warning") tg.HapticFeedback.notificationOccurred(kind);
    else tg.HapticFeedback.impactOccurred(kind);
  } catch (_) {}
}

// Tactile click ripple on ripple-host buttons
document.addEventListener("pointerdown", (e) => {
  const host = e.target.closest(".ripple-host");
  if (!host) return;
  const rect = host.getBoundingClientRect();
  const size = Math.max(rect.width, rect.height);
  const ripple = document.createElement("span");
  ripple.className = "click-ripple";
  ripple.style.width = `${size}px`;
  ripple.style.height = `${size}px`;
  ripple.style.left = `${e.clientX - rect.left - size / 2}px`;
  ripple.style.top = `${e.clientY - rect.top - size / 2}px`;
  host.appendChild(ripple);
  ripple.addEventListener("animationend", () => ripple.remove(), { once: true });
});

function stripLeadingEmoji(str) {
  return String(str || "").replace(/^[\p{Extended_Pictographic}\uFE0F\u200D\s]+/u, "").trim();
}

function apiHeaders(isJson = true) {
  const h = {};
  if (isJson) h["Content-Type"] = "application/json";
  if (tg && tg.initData) {
    h["X-Telegram-Init-Data"] = tg.initData;
  } else {
    const p = new URLSearchParams(location.search);
    h["X-Dev-User-Id"] = p.get("dev_user") || "100001";
  }
  return h;
}

async function api(path, opts = {}) {
  const isForm = opts.body instanceof FormData;
  const res = await fetch(path, {
    ...opts,
    headers: { ...apiHeaders(!isForm), ...(opts.headers || {}) },
  });
  const data = await res.json().catch(() => ({}));
  if (!res.ok) throw new Error(data.detail || "Ошибка запроса");
  return data;
}

function toast(msg, isError = false) {
  haptic(isError ? "error" : "success");
  const el = document.getElementById("toast");
  el.textContent = msg;
  el.classList.remove("hidden");
  clearTimeout(state.toastTimer);
  state.toastTimer = setTimeout(() => el.classList.add("hidden"), 2500);
}

function esc(s) {
  return String(s ?? "")
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;");
}

function safeUrl(u) {
  const s = String(u || "").trim();
  return s.startsWith("https://") || s.startsWith("http://") ? s : "#";
}

function openModal(id) {
  haptic("light");
  const el = document.getElementById(id);
  el.classList.remove("closing", "hidden");
  if (tg && tg.BackButton) {
    tg.BackButton.show();
    tg.BackButton.onClick(closeAllModals);
  }
}

function closeAllModals() {
  const openModals = Array.from(document.querySelectorAll(".modal:not(.hidden)"));
  if (!openModals.length) return;
  openModals.forEach((m) => {
    m.classList.add("closing");
    setTimeout(() => {
      m.classList.remove("closing");
      m.classList.add("hidden");
    }, 180);
  });
  if (tg && tg.BackButton) {
    tg.BackButton.hide();
  }
}

function askConfirm(text, onConfirm) {
  document.getElementById("mc-text").textContent = text;
  state.confirmAction = onConfirm;
  openModal("modal-confirm");
}

function syncScheduleRoleControl(role) {
  document.getElementById("sch-mode").value = role;
  document.getElementById("sch-target-lbl").textContent = role === "teacher" ? "Преподаватель" : "Группа";
  const idx = role === "teacher" ? "1" : "0";
  document.getElementById("sch-role-seg").style.setProperty("--seg-idx", idx);
  document.querySelectorAll(".sch-role-btn").forEach((b) => {
    b.classList.toggle("active", b.dataset.role === role);
  });
}

function updateProfileBadge(u) {
  const hasTarget = u.role === "teacher" ? Boolean(u.teacher_key) : Boolean(u.group_name);
  const label = u.role === "teacher"
    ? (u.teacher_display || "Выбрать преподавателя")
    : `${u.group_name || "Выбрать группу"} · ${u.campus === "economy" ? "Авиамоторная" : "1905 года"}`;
  document.getElementById("user-badge").textContent = label;
  const dot = document.querySelector(".status-dot");
  if (dot) dot.style.background = hasTarget ? "var(--green)" : "var(--orange)";
}

function switchTab(tab) {
  haptic("select");
  document.querySelectorAll(".view").forEach((v) => v.classList.remove("active"));
  document.querySelectorAll(".nav-btn").forEach((b) => b.classList.remove("active"));
  const v = document.getElementById(`view-${tab}`);
  const b = document.querySelector(`.nav-btn[data-tab="${tab}"]`);
  if (v) v.classList.add("active");
  if (b) b.classList.add("active");
  if (tab === "schedule") loadSchedule();
  if (tab === "notifications") loadNotifications();
  if (tab === "about") loadAbout();
  if (tab === "esports") loadEsports();
}

function playerStatusLabel(p) {
  const st = p.availability_status || "looking";
  if (st === "not_looking" && p.busy_label) return p.busy_label;
  return STATUS_LABELS[st] || st;
}

function ageLabel(days) {
  const d = Number(days || 0);
  if (d <= 0) return "сегодня";
  return `${d} дн. назад`;
}

async function init() {
  try {
    state.bootstrap = await api("/api/bootstrap");
    const u = state.bootstrap.user;
    updateProfileBadge(u);
    if (state.bootstrap.is_admin) {
      document.getElementById("btn-admin").classList.remove("hidden");
    }

    syncScheduleRoleControl(u.role || "student");
    document.getElementById("sch-campus").value = u.campus || "it";
    document.getElementById("sch-search").value = u.role === "teacher" ? (u.teacher_key || "") : (u.group_name || "");
    await refreshDirectory();

    const hash = (location.hash || "").replace("#", "");
    const initialTab = ["esports", "schedule", "notifications", "about"].includes(hash) ? hash : "esports";
    switchTab(initialTab);
  } catch (e) {
    toast(e.message, true);
  }
}

function shuffleIds(items) {
  const ids = items.map((x) => x.id);
  for (let i = ids.length - 1; i > 0; i--) {
    const j = Math.floor(Math.random() * (i + 1));
    [ids[i], ids[j]] = [ids[j], ids[i]];
  }
  return ids;
}

function renderTeamAvatar(team, cls = "") {
  if (team.avatar_url) {
    return `<div class="team-avatar ${cls}"><img src="${esc(team.avatar_url)}" alt="${esc(team.name)}" /></div>`;
  }
  const letters = (team.tag || team.name || "KBT").slice(0, 3).toUpperCase();
  return `<div class="team-avatar ${cls}">${esc(letters)}</div>`;
}

function renderEmptyState(iconSvg, title, sub, btnId = "", btnText = "") {
  const btn = btnId
    ? `<button id="${esc(btnId)}" class="ios-tint-pill pressable" style="margin-top:4px;" type="button">${esc(btnText)}</button>`
    : "";
  return `
    <div class="empty-state stagger-item">
      <div class="empty-icon">${iconSvg}</div>
      <div class="empty-title">${esc(title)}</div>
      <div class="empty-sub">${esc(sub)}</div>
      ${btn}
    </div>
  `;
}

function renderPlayersDeck(players, animateMode = "") {
  const deckEl = document.getElementById("esp-players-deck");
  if (!players.length) {
    deckEl.innerHTML = renderEmptyState(
      `<svg viewBox="0 0 24 24" width="32" height="32" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="12" cy="8" r="4"/><path d="M4 20c0-4 4-6 8-6s8 2 8 6"/></svg>`,
      "Анкет нет",
      "По выбранному фильтру пока нет игроков.",
      "empty-deck-create",
      "Создать анкету"
    );
    document.getElementById("empty-deck-create")?.addEventListener("click", () => openPlayerModal(null));
    return;
  }
  if (!state.deckOrder.length || state.deckIdx >= state.deckOrder.length) {
    state.deckOrder = shuffleIds(players);
    state.deckIdx = 0;
  }
  const curId = state.deckOrder[state.deckIdx];
  const p = players.find((x) => x.id === curId) || players[0];
  const st = p.availability_status || "looking";
  const initials = (p.nickname || "KB").slice(0, 2).toUpperCase();

  deckEl.innerHTML = `
    <div id="active-deck-card" class="deck-card ${animateMode === "shuffle" ? "fly-shuffle" : ""}">
      <div class="row-between deck-meta">
        <span>${state.deckIdx + 1} из ${players.length}</span>
        <span class="chip-subtle">${esc(p.game_name)}</span>
      </div>
      <div style="display:flex;align-items:center;gap:13px;">
        <div class="deck-avatar">${esc(initials)}</div>
        <div style="flex:1;min-width:0;">
          <div class="row-between">
            <h3 class="entity-title">${esc(p.nickname)}</h3>
            <span class="status-pill st-${esc(st)}">${esc(playerStatusLabel(p))}</span>
          </div>
          <div class="entity-sub">${p.group_name ? `Группа ${esc(p.group_name)}` : "Студент КБТ"}</div>
        </div>
      </div>
      <div class="kv-list">
        <span>Ранг <b>${esc(p.rank_text || "—")}</b></span>
        <span>Роль <b>${esc(p.role_text || "—")}</b></span>
        ${p.contact ? `<span>Контакт <b>${esc(p.contact)}</b></span>` : ""}
      </div>
      ${p.bio ? `<p class="entity-sub" style="margin-top:10px;">${esc(p.bio)}</p>` : ""}
      <div class="deck-actions">
        <button id="deck-skip" class="btn btn-secondary btn-sm pressable" type="button">Дальше</button>
        <button id="deck-contact" class="btn btn-primary btn-sm pressable ripple-host" type="button">Написать</button>
        <button id="deck-rand" class="btn btn-secondary btn-sm pressable" type="button">Случайно</button>
      </div>
    </div>
  `;

  const card = document.getElementById("active-deck-card");

  const nextWithFly = () => {
    haptic("light");
    card.classList.add("fly-left");
    setTimeout(() => {
      state.deckIdx += 1;
      renderPlayersDeck(players, "shuffle");
    }, 180);
  };

  document.getElementById("deck-skip").addEventListener("click", nextWithFly);
  document.getElementById("deck-rand").addEventListener("click", () => {
    haptic("medium");
    state.deckOrder = shuffleIds(players);
    state.deckIdx = 0;
    renderPlayersDeck(players, "shuffle");
  });
  document.getElementById("deck-contact").addEventListener("click", () => {
    haptic("medium");
    if (p.contact && p.contact.startsWith("@") && tg && tg.openTelegramLink) {
      tg.openTelegramLink(`https://t.me/${p.contact.slice(1)}`);
    } else if (p.contact && navigator.clipboard) {
      navigator.clipboard.writeText(p.contact).catch(() => {});
      toast(`Скопировано: ${p.contact}`);
    } else {
      toast(p.contact || "Контакт не указан");
    }
  });

  let startX = 0;
  let dragging = false;
  card.addEventListener("pointerdown", (e) => {
    if (e.target.closest("button")) return;
    startX = e.clientX;
    dragging = true;
  });
  card.addEventListener("pointermove", (e) => {
    if (!dragging) return;
    const dx = e.clientX - startX;
    if (Math.abs(dx) > 8) {
      card.style.transition = "none";
      card.style.transform = `translateX(${dx}px) rotate(${dx * 0.035}deg)`;
    }
  });
  const endSwipe = (e) => {
    if (!dragging) return;
    dragging = false;
    card.style.transition = "";
    const dx = e.clientX - startX;
    if (Math.abs(dx) > 80) nextWithFly();
    else card.style.transform = "";
  };
  card.addEventListener("pointerup", endSwipe);
  card.addEventListener("pointercancel", endSwipe);
}

function openPlayerModal(existing = null) {
  const form = document.getElementById("form-player");
  form.reset();
  if (existing) {
    document.getElementById("mp-title").textContent = "Анкета";
    document.getElementById("mp-game").value = String(existing.game_id);
    document.getElementById("mp-nick").value = existing.nickname || "";
    document.getElementById("mp-status").value = existing.availability_status || "looking";
    document.getElementById("mp-rank").value = existing.rank_text || "";
    document.getElementById("mp-role").value = existing.role_text || "";
    document.getElementById("mp-contact").value = existing.contact || "";
    document.getElementById("mp-bio").value = existing.bio || "";
  } else {
    document.getElementById("mp-title").textContent = "Новая анкета";
    document.getElementById("mp-status").value = "looking";
  }
  openModal("modal-player");
}

function setTeamPreview(avatarUrl, label = "КБТ") {
  const prev = document.getElementById("mt-avatar-preview");
  const clearBtn = document.getElementById("mt-avatar-clear");
  document.getElementById("mt-avatar-url").value = avatarUrl || "";
  if (avatarUrl) {
    prev.innerHTML = `<img src="${esc(avatarUrl)}" alt="Team" />`;
    clearBtn.classList.remove("hidden");
  } else {
    prev.textContent = label.slice(0, 3).toUpperCase();
    clearBtn.classList.add("hidden");
  }
}

function openTeamModal(existing = null) {
  const form = document.getElementById("form-team");
  form.reset();
  if (existing) {
    document.getElementById("mt-title").textContent = "Редактирование";
    document.getElementById("mt-submit").textContent = "Сохранить";
    document.getElementById("mt-id").value = String(existing.id);
    document.getElementById("mt-game").value = String(existing.game_id);
    document.getElementById("mt-game").disabled = true;
    document.getElementById("mt-name").value = existing.name || "";
    document.getElementById("mt-tag").value = existing.tag || "";
    document.getElementById("mt-max").value = String(existing.max_members || 5);
    document.getElementById("mt-capnick").value = "";
    document.getElementById("mt-roles").value = existing.needed_roles || "";
    document.getElementById("mt-contact").value = existing.contact || "";
    document.getElementById("mt-desc").value = existing.description || "";
    setTeamPreview(existing.avatar_url || "", existing.tag || existing.name || "КБТ");
  } else {
    document.getElementById("mt-title").textContent = "Новая команда";
    document.getElementById("mt-submit").textContent = "Создать команду";
    document.getElementById("mt-id").value = "";
    document.getElementById("mt-game").disabled = false;
    setTeamPreview("", "КБТ");
  }
  openModal("modal-team");
}

async function openProfileSheet() {
  const u = state.bootstrap?.user || {};
  document.getElementById("pf-role").value = u.role || "student";
  document.getElementById("pf-campus").value = u.campus || "it";
  document.getElementById("pf-target").value = u.role === "teacher" ? (u.teacher_display || u.teacher_key || "") : (u.group_name || "");
  await refreshProfileDirectory();
  openModal("modal-profile");
}

async function refreshProfileDirectory() {
  const role = document.getElementById("pf-role").value;
  const campus = document.getElementById("pf-campus").value;
  const dir = await api(`/api/directory?campus=${campus}`);
  const dl = document.getElementById("pf-targets-list");
  if (role === "teacher") {
    dl.innerHTML = dir.teachers.map((t) => `<option value="${esc(t.teacher_key)}">${esc(t.teacher_display)}</option>`).join("");
  } else {
    dl.innerHTML = dir.groups.map((g) => `<option value="${esc(g)}"></option>`).join("");
  }
}

async function loadEsports() {
  const reqId = ++state.esportsReqSeq;
  const qs = new URLSearchParams();
  if (state.selectedGameId) qs.set("game_id", String(state.selectedGameId));
  if (state.statusFilter) qs.set("availability_status", state.statusFilter);
  const activeQuery = state.espSubtab === "players" ? state.playerSearch : state.teamSearch;
  if (activeQuery) qs.set("search", activeQuery);
  if (state.onlyOpenTeams) qs.set("only_open", "true");
  const q = qs.toString() ? `?${qs.toString()}` : "";
  const data = await api(`/api/esports/overview${q}`);
  if (reqId !== state.esportsReqSeq) return;
  state.lastOverview = data;

  const cleanTitle = stripLeadingEmoji(data.settings.title).replace(/\s*·\s*Киберспорт$/i, "") || "КБТ Движуха";
  document.getElementById("esp-title").textContent = cleanTitle;
  document.getElementById("esp-text").textContent = data.settings.text || "Команды, поиск тиммейтов и турниры колледжа";
  document.getElementById("esp-group-link").href = safeUrl(data.settings.group_url);

  // Clean monochrome Apple pills — zero colored dots!
  const chips = document.getElementById("esp-games-filter");
  chips.innerHTML = `<button class="chip ${state.selectedGameId === null ? "active" : ""}" data-gid="" type="button">Все</button>` +
    data.games.map((g) => `<button class="chip ${state.selectedGameId === g.id ? "active" : ""}" data-gid="${g.id}" type="button">${esc(g.name)}</button>`).join("");
  chips.querySelectorAll(".chip").forEach((c) => {
    c.addEventListener("click", () => {
      haptic("select");
      state.selectedGameId = c.dataset.gid ? Number(c.dataset.gid) : null;
      state.deckOrder = [];
      loadEsports();
    });
  });

  const opts = data.games.map((g) => `<option value="${g.id}">${esc(g.name)}</option>`).join("");
  document.getElementById("mp-game").innerHTML = opts;
  document.getElementById("mt-game").innerHTML = opts;

  const badge = document.getElementById("apps-badge");
  if (data.incoming_applications.length > 0) {
    badge.textContent = String(data.incoming_applications.length);
    badge.classList.remove("hidden");
  } else {
    badge.classList.add("hidden");
  }

  // Teams
  const teamsEl = document.getElementById("esp-teams-list");
  if (!data.teams.length) {
    const hasFilter = Boolean(state.teamSearch || state.onlyOpenTeams || state.selectedGameId);
    teamsEl.innerHTML = renderEmptyState(
      `<svg viewBox="0 0 24 24" width="32" height="32" fill="none" stroke="currentColor" stroke-width="1.6" stroke-linecap="round" stroke-linejoin="round"><path d="M17 21v-2a4 4 0 0 0-4-4H5a4 4 0 0 0-4 4v2"/><circle cx="9" cy="7" r="4"/><path d="M23 21v-2a4 4 0 0 0-3-3.87"/><path d="M16 3.13a4 4 0 0 1 0 7.75"/></svg>`,
      hasFilter ? "Команды не найдены" : "Пока нет команд",
      hasFilter ? "Попробуй изменить запрос или выключить фильтр набора." : "Создай команду и открой набор игроков на турнир.",
      hasFilter ? "" : "empty-create-team",
      "Создать команду"
    );
    document.getElementById("empty-create-team")?.addEventListener("click", () => openTeamModal(null));
  } else {
    teamsEl.innerHTML = data.teams.map((t, idx) => {
      const isFull = Boolean(t.is_full);
      const membersTxt = (t.members || []).map((m) => esc(m.nickname)).join(", ");
      const actionBtn = t.is_member
        ? `<span class="status-pill st-looking">В составе</span>`
        : isFull
          ? `<span class="status-pill st-not_looking">Полная тима</span>`
          : `<button class="ios-tint-pill apply-btn pressable" data-tid="${t.id}" data-tname="${esc(t.name)}" type="button">Вступить</button>`;
      const recSub = isFull
        ? `Полная тима · ${t.members_count}/${t.max_members}`
        : `Открыт набор · ${t.members_count} из ${t.max_members}`;
      return `
        <div class="entity-card stagger-item" style="--i:${idx};">
          <div class="team-head">
            ${renderTeamAvatar(t)}
            <div style="flex:1;min-width:0;">
              <div class="row-between">
                <h3 class="entity-title">${t.tag ? `${esc(t.tag)} · ` : ""}${esc(t.name)}</h3>
                ${actionBtn}
              </div>
              <div class="entity-sub">${esc(t.game_name)} · ${esc(recSub)}</div>
            </div>
          </div>
          ${t.description ? `<p class="entity-sub" style="margin-top:10px;">${esc(t.description)}</p>` : ""}
          <div class="kv-list">
            <span>Ищут <b>${esc(t.needed_roles || "любые роли")}</b></span>
            <span>Состав <b>${membersTxt || "—"}</b></span>
            ${t.contact ? `<span>Связь <b>${esc(t.contact)}</b></span>` : ""}
          </div>
        </div>
      `;
    }).join("");

    teamsEl.querySelectorAll(".apply-btn").forEach((b) => {
      b.addEventListener("click", () => {
        document.getElementById("ma-team-id").value = b.dataset.tid;
        document.getElementById("ma-team-label").textContent = `Команда: ${b.dataset.tname}`;
        document.getElementById("ma-message").value = "";
        openModal("modal-apply");
      });
    });
  }

  // Players list
  const playersEl = document.getElementById("esp-players-list");
  if (!data.players.length) {
    const hasPFilter = Boolean(state.playerSearch || state.statusFilter || state.selectedGameId);
    playersEl.innerHTML = renderEmptyState(
      `<svg viewBox="0 0 24 24" width="32" height="32" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="12" cy="8" r="4"/><path d="M4 20c0-4 4-6 8-6s8 2 8 6"/></svg>`,
      hasPFilter ? "Анкеты не найдены" : "Анкет пока нет",
      hasPFilter ? "Измени запрос поиска или фильтр статуса." : "Заполни карточку игрока, чтобы капитаны могли позвать в состав.",
      hasPFilter ? "" : "empty-create-player",
      "Создать анкету"
    );
    document.getElementById("empty-create-player")?.addEventListener("click", () => openPlayerModal(null));
  } else {
    playersEl.innerHTML = data.players.map((p, idx) => {
      const st = p.availability_status || "looking";
      return `
        <div class="entity-card stagger-item" style="--i:${idx};">
          <div class="row-between">
            <div>
              <h3 class="entity-title">${esc(p.nickname)}</h3>
              <div class="entity-sub">${esc(p.game_name)}${p.group_name ? ` · ${esc(p.group_name)}` : ""} · ${ageLabel(p.inactive_days)}</div>
            </div>
            <span class="status-pill st-${esc(st)}">${esc(playerStatusLabel(p))}</span>
          </div>
          ${p.bio ? `<p class="entity-sub" style="margin-top:8px;">${esc(p.bio)}</p>` : ""}
          <div class="kv-list">
            <span>Ранг <b>${esc(p.rank_text || "—")}</b></span>
            <span>Роль <b>${esc(p.role_text || "—")}</b></span>
            ${p.contact ? `<span>Контакт <b>${esc(p.contact)}</b></span>` : ""}
          </div>
        </div>
      `;
    }).join("");
  }
  renderPlayersDeck(data.players);

  // My panel
  const myEl = document.getElementById("esp-my-panel");
  const appsHtml = data.incoming_applications.length
    ? data.incoming_applications.map((a) => `
        <div class="entity-card stagger-item">
          <div class="row-between">
            <h3 class="entity-title">Заявка в ${esc(a.team_name)}</h3>
            <span class="chip-subtle">${esc(a.game_name)}</span>
          </div>
          <div class="entity-sub">Игрок: ${esc(a.player_nickname || a.applicant_username || "Игрок")} (${esc(a.player_rank || "—")})</div>
          ${a.message ? `<p class="entity-sub" style="margin-top:6px;">${esc(a.message)}</p>` : ""}
          <div class="actions-row">
            <button class="btn btn-primary btn-sm decide-btn pressable" data-aid="${a.id}" data-ok="1" type="button">Принять</button>
            <button class="btn btn-danger btn-sm decide-btn pressable" data-aid="${a.id}" data-ok="0" type="button">Отклонить</button>
          </div>
        </div>
      `).join("")
    : "";

  const myProfHtml = data.my_profiles.length
    ? data.my_profiles.map((p) => {
        const st = p.availability_status || "looking";
        return `
          <div class="entity-card stagger-item">
            <div class="row-between">
              <div>
                <h3 class="entity-title">${esc(p.nickname)}</h3>
                <div class="entity-sub">${esc(p.game_name)} · обновлено ${ageLabel(p.inactive_days)}</div>
              </div>
              <div style="display:flex;gap:6px;">
                <button class="ios-tint-pill bump-prof pressable" data-pid="${p.id}" type="button" style="padding:6px 11px;font-size:12.5px;">Поднять</button>
                <button class="btn btn-secondary btn-sm edit-prof pressable" data-pid="${p.id}" type="button">Изм.</button>
                <button class="btn btn-danger btn-sm del-prof pressable" data-pid="${p.id}" data-nick="${esc(p.nickname)}" type="button">Удалить</button>
              </div>
            </div>
            <div class="status-segment">
              <button class="st-btn ${st === "looking" ? "active" : ""}" data-pid="${p.id}" data-st="looking" type="button">Ищу</button>
              <button class="st-btn ${st === "standin" ? "active" : ""}" data-pid="${p.id}" data-st="standin" type="button">На замену</button>
              <button class="st-btn ${st === "not_looking" ? "active" : ""}" data-pid="${p.id}" data-st="not_looking" type="button">Занят в тиме</button>
            </div>
          </div>
        `;
      }).join("")
    : renderEmptyState(
        `<svg viewBox="0 0 24 24" width="32" height="32" fill="none" stroke="currentColor" stroke-width="1.6"><circle cx="12" cy="8" r="4"/><path d="M4 20c0-3.3 3.6-6 8-6s8 2.7 8 6"/></svg>`,
        "Нет активной анкеты",
        "Добавь анкету и переключай статус поиска в одно касание.",
        "my-empty-create-prof",
        "Создать анкету"
      );

  const myTeamsHtml = data.my_teams.map((t) => {
    const isFull = Boolean(t.is_full);
    const nonCapMembers = (t.members || []).filter((m) => !m.is_captain);
    const membersChips = nonCapMembers.length
      ? `<div class="member-pills">${nonCapMembers.map((m) => `<span class="member-chip">${esc(m.nickname)}<button class="kick-member-btn" data-tid="${t.id}" data-mid="${m.id}" data-nick="${esc(m.nickname)}" type="button" title="Исключить">✕</button></span>`).join("")}</div>`
      : "";
    return `
      <div class="entity-card stagger-item">
        <div class="row-between">
          <div class="team-head">
            ${renderTeamAvatar(t)}
            <div>
              <h3 class="entity-title">${esc(t.name)}</h3>
              <div class="entity-sub">${esc(t.game_name)} · ${t.members_count}/${t.max_members} чел. · ${ageLabel(t.inactive_days)}</div>
            </div>
          </div>
          <div style="display:flex;gap:6px;">
            <button class="ios-tint-pill bump-team pressable" data-tid="${t.id}" type="button" style="padding:6px 11px;font-size:12.5px;">Поднять</button>
            <button class="btn btn-secondary btn-sm edit-team pressable" data-tid="${t.id}" type="button">Изм.</button>
            <button class="btn btn-danger btn-sm del-team pressable" data-tid="${t.id}" data-tname="${esc(t.name)}" type="button">Удалить</button>
          </div>
        </div>
        ${membersChips}
        <div class="status-segment" style="grid-template-columns:1fr 1fr;">
          <button class="st-btn team-rec-btn ${!isFull ? "active" : ""}" data-tid="${t.id}" data-open="1" type="button">Открыт набор</button>
          <button class="st-btn team-rec-btn ${isFull ? "active" : ""}" data-tid="${t.id}" data-open="0" type="button">Полная тима</button>
        </div>
      </div>
    `;
  }).join("");

  myEl.innerHTML = appsHtml + myProfHtml + myTeamsHtml;
  document.getElementById("my-empty-create-prof")?.addEventListener("click", () => openPlayerModal(null));

  myEl.querySelectorAll(".decide-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await api(`/api/esports/applications/${b.dataset.aid}/decide`, {
          method: "POST",
          body: JSON.stringify({ accept: b.dataset.ok === "1" }),
        });
        toast(b.dataset.ok === "1" ? "Игрок принят" : "Заявка отклонена");
        loadEsports();
      } catch (e) { toast(e.message, true); }
    });
  });

  myEl.querySelectorAll(".st-btn:not(.team-rec-btn)").forEach((b) => {
    b.addEventListener("click", async () => {
      haptic("select");
      try {
        await api(`/api/esports/players/${b.dataset.pid}/status`, {
          method: "PATCH",
          body: JSON.stringify({ availability_status: b.dataset.st }),
        });
        toast("Статус обновлён");
        loadEsports();
      } catch (e) { toast(e.message, true); }
    });
  });

  myEl.querySelectorAll(".team-rec-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      haptic("select");
      try {
        await api(`/api/esports/teams/${b.dataset.tid}/recruiting`, {
          method: "PATCH",
          body: JSON.stringify({ is_recruiting: b.dataset.open === "1" }),
        });
        toast(b.dataset.open === "1" ? "Набор открыт" : "Отмечено: Полная тима");
        loadEsports();
      } catch (e) { toast(e.message, true); }
    });
  });

  myEl.querySelectorAll(".bump-prof").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await api(`/api/esports/players/${b.dataset.pid}/bump`, { method: "POST" });
        toast("Анкета поднята");
        loadEsports();
      } catch (e) { toast(e.message, true); }
    });
  });

  myEl.querySelectorAll(".bump-team").forEach((b) => {
    b.addEventListener("click", async () => {
      try {
        await api(`/api/esports/teams/${b.dataset.tid}/bump`, { method: "POST" });
        toast("Команда поднята");
        loadEsports();
      } catch (e) { toast(e.message, true); }
    });
  });

  myEl.querySelectorAll(".kick-member-btn").forEach((b) => {
    b.addEventListener("click", () => {
      askConfirm(`Исключить ${b.dataset.nick} из состава?`, async () => {
        await api(`/api/esports/teams/${b.dataset.tid}/members/${b.dataset.mid}`, { method: "DELETE" });
        toast("Игрок исключён");
        loadEsports();
      });
    });
  });

  myEl.querySelectorAll(".edit-prof").forEach((b) => {
    b.addEventListener("click", () => {
      const prof = data.my_profiles.find((x) => x.id === Number(b.dataset.pid));
      if (prof) openPlayerModal(prof);
    });
  });

  myEl.querySelectorAll(".del-prof").forEach((b) => {
    b.addEventListener("click", () => {
      askConfirm(`Удалить анкету «${b.dataset.nick}»?`, async () => {
        await api(`/api/esports/players/${b.dataset.pid}`, { method: "DELETE" });
        toast("Анкета удалена");
        loadEsports();
      });
    });
  });

  myEl.querySelectorAll(".edit-team").forEach((b) => {
    b.addEventListener("click", () => {
      const team = data.my_teams.find((x) => x.id === Number(b.dataset.tid));
      if (team) openTeamModal(team);
    });
  });

  myEl.querySelectorAll(".del-team").forEach((b) => {
    b.addEventListener("click", () => {
      askConfirm(`Удалить команду «${b.dataset.tname}»?`, async () => {
        await api(`/api/esports/teams/${b.dataset.tid}`, { method: "DELETE" });
        toast("Команда удалена");
        loadEsports();
      });
    });
  });
}

async function refreshDirectory() {
  const campus = document.getElementById("sch-campus").value;
  const mode = document.getElementById("sch-mode").value;
  const dir = await api(`/api/directory?campus=${campus}`);
  const dl = document.getElementById("sch-targets-list");
  if (mode === "teacher") {
    dl.innerHTML = dir.teachers.map((t) => `<option value="${esc(t.teacher_key)}">${esc(t.teacher_display)}</option>`).join("");
  } else {
    dl.innerHTML = dir.groups.map((g) => `<option value="${esc(g)}"></option>`).join("");
  }
}

async function loadSchedule() {
  const mode = document.getElementById("sch-mode").value;
  const campus = document.getElementById("sch-campus").value;
  const target = document.getElementById("sch-search").value.trim();
  const dateSel = document.getElementById("sch-date");
  const dateIso = dateSel.value;

  const qs = new URLSearchParams({ mode, campus });
  if (target) qs.set("target", target);
  if (dateIso) qs.set("date_iso", dateIso);

  const data = await api(`/api/schedule?${qs.toString()}`);
  if (!dateSel.options.length || dateSel.options.length !== data.dates.length) {
    dateSel.innerHTML = data.dates.map((d) => `<option value="${d.date_iso}">${d.date_iso}</option>`).join("");
    if (data.date_iso) dateSel.value = data.date_iso;
  }

  const banner = document.getElementById("sch-live-banner");
  const cur = data.lessons.find((l) => l.status === "current");
  const nxt = data.lessons.find((l) => l.status === "upcoming");
  if (data.is_today && cur) {
    banner.classList.remove("hidden");
    banner.innerHTML = `<div style="font-weight:600;font-size:15px;">Сейчас ${cur.pair_num} пара · ${esc(cur.subject)}</div><div class="ios-cell-sub">До звонка ${cur.minutes_left} мин (${cur.progress_pct}%)</div>`;
  } else if (data.is_today && nxt) {
    banner.classList.remove("hidden");
    banner.innerHTML = `<div style="font-weight:600;font-size:15px;">Перемена · далее ${nxt.pair_num} пара</div><div class="ios-cell-sub">Через ${nxt.minutes_left} мин · ${esc(nxt.subject)}${nxt.room ? ` · ${esc(nxt.room)}` : ""}</div>`;
  } else {
    banner.classList.add("hidden");
  }

  const container = document.getElementById("sch-lessons");
  if (!data.lessons.length) {
    container.innerHTML = renderEmptyState(
      `<svg viewBox="0 0 24 24" width="32" height="32" fill="none" stroke="currentColor" stroke-width="1.6"><rect x="3" y="4" width="18" height="18" rx="3"/><path d="M16 2v4M8 2v4M3 10h18"/></svg>`,
      target ? "Пар нет" : "Профиль не выбран",
      target ? "На выбранную дату занятий не найдено." : "Укажи группу или фамилию преподавателя.",
      target ? "" : "sch-empty-pick",
      "Выбрать группу"
    );
    document.getElementById("sch-empty-pick")?.addEventListener("click", openProfileSheet);
    return;
  }

  container.innerHTML = data.lessons.map((l, idx) => `
    <div class="lesson-row ${esc(l.status)} stagger-item" style="--i:${idx};">
      <div class="lesson-time-col">
        <b>${esc(l.start_time)}</b>
        <span>${esc(l.end_time)}</span>
      </div>
      <div class="lesson-bar"></div>
      <div class="lesson-body">
        <div class="row-between">
          <span class="ios-cell-sub" style="margin:0;">${l.pair_num} пара · ${l.campus === "it" ? "1905 года" : "Авиамоторная"}</span>
          ${l.room ? `<span class="chip-subtle">${esc(l.room)}</span>` : ""}
        </div>
        <div class="lesson-subj" style="margin-top:3px;">${esc(l.subject)}</div>
        <div class="lesson-meta">${mode === "teacher" ? esc(l.group_name) : esc(l.teacher_raw || "Преподаватель не указан")}</div>
        ${l.status === "current" ? `<div class="progress-bar"><div class="progress-fill" style="width:${l.progress_pct}%"></div></div>` : ""}
      </div>
    </div>
  `).join("");
}

async function loadNotifications() {
  const n = await api("/api/notifications");
  document.getElementById("ntf-morning-on").checked = n.morning_enabled;
  document.getElementById("ntf-morning-time").value = n.morning_time;
  document.getElementById("ntf-evening-on").checked = n.evening_enabled;
  document.getElementById("ntf-evening-time").value = n.evening_time || "20:00";
  document.getElementById("ntf-next-on").checked = n.next_lesson_enabled;
  document.getElementById("ntf-before-each").value = String(n.before_each_min || 0);
  document.getElementById("ntf-changes-on").checked = n.changes_enabled;
  document.getElementById("ntf-lead").value = String(n.first_lesson_alert_min || 0);
  document.getElementById("ntf-empty-on").checked = n.notify_empty_morning;
}

async function loadAbout() {
  const data = await api("/api/about");
  document.getElementById("about-title").textContent = stripLeadingEmoji(data.title) || "О проекте и сборке ПК";
  document.getElementById("about-text").textContent = data.text;
  const link = document.getElementById("about-pc-link");
  link.querySelector("span").textContent = stripLeadingEmoji(data.pc_channel_title) || "Открыть Telegram-канал";
  link.href = safeUrl(data.pc_channel_url);

  document.getElementById("hub-modules").innerHTML = (data.hub_modules || []).map((m) => `
    <div class="ios-cell">
      <div>
        <div class="ios-cell-label">${esc(stripLeadingEmoji(m.title))}</div>
        <div class="ios-cell-sub">${esc(m.description)}</div>
      </div>
      <span class="status-pill ${m.status === "Скоро" ? "st-standin" : "st-looking"}">${esc(m.status)}</span>
    </div>
  `).join("");
}

// Navigation & Segmented Controls
document.querySelectorAll(".nav-btn").forEach((b) => {
  b.addEventListener("click", () => switchTab(b.dataset.tab));
});

document.querySelectorAll("#esp-segmented .seg-btn").forEach((b) => {
  b.addEventListener("click", () => {
    haptic("select");
    document.querySelectorAll("#esp-segmented .seg-btn").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    document.getElementById("esp-segmented").style.setProperty("--seg-idx", b.dataset.idx || "0");
    const t = b.dataset.esptab;
    state.espSubtab = t;
    document.getElementById("esp-teams-wrap").classList.toggle("hidden", t !== "teams");
    document.getElementById("esp-players-wrap").classList.toggle("hidden", t !== "players");
    document.getElementById("esp-my-panel").classList.toggle("hidden", t !== "my");
    loadEsports();
  });
});

// Search bars & open-recruitment toggle
function scheduleEsportsSearch() {
  clearTimeout(state.searchTimer);
  state.searchTimer = setTimeout(() => {
    state.deckOrder = [];
    loadEsports();
  }, 180);
}

const teamSearchInp = document.getElementById("esp-team-search");
const teamSearchClear = document.getElementById("esp-team-search-clear");
teamSearchInp.addEventListener("input", () => {
  state.teamSearch = teamSearchInp.value.trim();
  teamSearchClear.classList.toggle("hidden", !state.teamSearch);
  scheduleEsportsSearch();
});
teamSearchClear.addEventListener("click", () => {
  teamSearchInp.value = "";
  state.teamSearch = "";
  teamSearchClear.classList.add("hidden");
  loadEsports();
});

document.getElementById("btn-only-open-teams").addEventListener("click", (e) => {
  haptic("select");
  state.onlyOpenTeams = !state.onlyOpenTeams;
  e.currentTarget.classList.toggle("active", state.onlyOpenTeams);
  loadEsports();
});

const playerSearchInp = document.getElementById("esp-player-search");
const playerSearchClear = document.getElementById("esp-player-search-clear");
playerSearchInp.addEventListener("input", () => {
  state.playerSearch = playerSearchInp.value.trim();
  playerSearchClear.classList.toggle("hidden", !state.playerSearch);
  scheduleEsportsSearch();
});
playerSearchClear.addEventListener("click", () => {
  playerSearchInp.value = "";
  state.playerSearch = "";
  playerSearchClear.classList.add("hidden");
  state.deckOrder = [];
  loadEsports();
});

// Admin Moderation & Auto-Cleanup Sheet
function renderAdminItems() {
  const listEl = document.getElementById("adm-items-list");
  const d = state.adminData;
  if (!d) return;
  const mode = document.getElementById("adm-filter").value;

  const items = [];
  (d.teams || []).forEach((t) => {
    const isBusy = Boolean(t.is_full);
    const days = Number(t.inactive_days || 0);
    if (mode === "stale" && days < 7) return;
    if (mode === "busy" && !isBusy) return;
    items.push({
      kind: "team",
      id: t.id,
      title: `${t.tag ? t.tag + " · " : ""}${t.name}`,
      sub: `Команда · ${t.game_name} · ${isBusy ? "Полная тима" : `Набор ${t.members_count}/${t.max_members}`} · ${ageLabel(days)}`,
    });
  });
  (d.players || []).forEach((p) => {
    const isBusy = p.availability_status === "not_looking";
    const days = Number(p.inactive_days || 0);
    if (mode === "stale" && days < 7) return;
    if (mode === "busy" && !isBusy) return;
    items.push({
      kind: "player",
      id: p.id,
      title: p.nickname,
      sub: `Игрок · ${p.game_name} · ${playerStatusLabel(p)} · ${ageLabel(days)}`,
    });
  });

  if (!items.length) {
    listEl.innerHTML = `<div class="entity-card"><div class="ios-cell-sub" style="text-align:center;">По выбранному фильтру карточек нет.</div></div>`;
    return;
  }

  listEl.innerHTML = items.map((it) => `
    <div class="entity-card row-between">
      <div style="min-width:0;">
        <h3 class="entity-title">${esc(it.title)}</h3>
        <div class="entity-sub">${esc(it.sub)}</div>
      </div>
      <button class="btn btn-danger btn-sm adm-del-btn pressable" data-kind="${it.kind}" data-id="${it.id}" type="button">Удалить</button>
    </div>
  `).join("");

  listEl.querySelectorAll(".adm-del-btn").forEach((b) => {
    b.addEventListener("click", async () => {
      const path = b.dataset.kind === "team"
        ? `/api/admin/esports/teams/${b.dataset.id}`
        : `/api/admin/esports/players/${b.dataset.id}`;
      try {
        await api(path, { method: "DELETE" });
        toast("Удалено");
        await loadAdminSheet(false);
        loadEsports();
      } catch (e) { toast(e.message, true); }
    });
  });
}

async function loadAdminSheet(open = true) {
  try {
    const d = await api("/api/admin/esports");
    state.adminData = d;
    const sel = document.getElementById("adm-ttl-select");
    const ttlStr = String(d.inactive_days_ttl ?? 30);
    if (Array.from(sel.options).some((o) => o.value === ttlStr)) {
      sel.value = ttlStr;
    }
    renderAdminItems();
    if (open) openModal("modal-admin");
  } catch (e) { toast(e.message, true); }
}

document.getElementById("btn-admin").addEventListener("click", () => loadAdminSheet(true));
document.getElementById("adm-filter").addEventListener("change", renderAdminItems);
document.getElementById("adm-ttl-select").addEventListener("change", async (e) => {
  try {
    await api("/api/admin/esports/ttl", {
      method: "POST",
      body: JSON.stringify({ days: Number(e.target.value) }),
    });
    toast("Срок автоудаления сохранён");
  } catch (err) { toast(err.message, true); }
});
document.getElementById("btn-adm-cleanup").addEventListener("click", async () => {
  const days = Number(document.getElementById("adm-ttl-select").value) || 30;
  try {
    const res = await api("/api/admin/esports/cleanup", {
      method: "POST",
      body: JSON.stringify({ days }),
    });
    toast(`Удалено: анкет ${res.players_deleted}, команд ${res.teams_deleted}`);
    await loadAdminSheet(false);
    loadEsports();
  } catch (err) { toast(err.message, true); }
});

document.getElementById("btn-adm-announce").addEventListener("click", async (e) => {
  const btn = e.currentTarget;
  const textEl = document.getElementById("adm-an-text");
  const text = textEl.value.trim();
  if (text.length < 2) {
    toast("Введи текст анонса", true);
    return;
  }
  btn.disabled = true;
  const prevLabel = btn.textContent;
  btn.textContent = "Отправка...";
  try {
    const res = await api("/api/admin/announce", {
      method: "POST",
      body: JSON.stringify({
        audience: document.getElementById("adm-an-audience").value,
        text,
        add_header: true,
        pin: document.getElementById("adm-an-pin").checked,
        silent: false,
        button_title: document.getElementById("adm-an-btn-title").value.trim(),
        button_url: document.getElementById("adm-an-btn-url").value.trim(),
      }),
    });
    textEl.value = "";
    document.getElementById("adm-an-btn-title").value = "";
    document.getElementById("adm-an-btn-url").value = "";
    document.getElementById("adm-an-pin").checked = false;
    toast(`Анонс доставлен: ${res.ok} из ${res.total}`);
  } catch (err) {
    toast(err.message, true);
  } finally {
    btn.disabled = false;
    btn.textContent = prevLabel;
  }
});

document.querySelectorAll(".sch-role-btn").forEach((b) => {
  b.addEventListener("click", async () => {
    haptic("select");
    syncScheduleRoleControl(b.dataset.role);
    document.getElementById("sch-search").value = "";
    await refreshDirectory();
    loadSchedule();
  });
});

document.querySelectorAll(".pill-btn").forEach((b) => {
  b.addEventListener("click", () => {
    haptic("select");
    document.querySelectorAll(".pill-btn").forEach((x) => x.classList.remove("active"));
    b.classList.add("active");
    document.getElementById("player-view-switch").style.setProperty("--pill-idx", b.dataset.idx || "0");
    state.playerView = b.dataset.pview;
    document.getElementById("esp-players-list").classList.toggle("hidden", state.playerView !== "list");
    document.getElementById("esp-players-deck").classList.toggle("hidden", state.playerView !== "deck");
  });
});

document.getElementById("esp-status-filter").addEventListener("change", (e) => {
  haptic("select");
  state.statusFilter = e.target.value;
  state.deckOrder = [];
  loadEsports();
});

document.getElementById("btn-refresh").addEventListener("click", () => {
  const icon = document.getElementById("refresh-icon");
  icon.classList.remove("spin-once");
  void icon.offsetWidth;
  icon.classList.add("spin-once");
  const active = document.querySelector(".nav-btn.active")?.dataset.tab || "esports";
  switchTab(active);
  toast("Обновлено");
});

document.getElementById("btn-profile-pill").addEventListener("click", openProfileSheet);
document.getElementById("pf-role").addEventListener("change", refreshProfileDirectory);
document.getElementById("pf-campus").addEventListener("change", refreshProfileDirectory);

document.getElementById("form-profile").addEventListener("submit", async (e) => {
  e.preventDefault();
  const role = document.getElementById("pf-role").value;
  const campus = document.getElementById("pf-campus").value;
  const target = document.getElementById("pf-target").value.trim();
  try {
    const res = await api("/api/profile", {
      method: "POST",
      body: JSON.stringify({
        role,
        campus,
        group_name: role === "student" ? target : "",
        teacher_key: role === "teacher" ? target.toLowerCase() : "",
        teacher_display: role === "teacher" ? target : "",
      }),
    });
    state.bootstrap.user = res.user;
    updateProfileBadge(res.user);
    syncScheduleRoleControl(role);
    document.getElementById("sch-campus").value = campus;
    document.getElementById("sch-search").value = role === "teacher" ? target.toLowerCase() : target;
    closeAllModals();
    toast("Профиль сохранён");
    if (document.getElementById("view-schedule").classList.contains("active")) loadSchedule();
  } catch (err) { toast(err.message, true); }
});

document.getElementById("btn-open-player-modal").addEventListener("click", () => openPlayerModal(null));
document.getElementById("btn-open-team-modal").addEventListener("click", () => openTeamModal(null));

document.querySelectorAll(".close-modal").forEach((b) => {
  b.addEventListener("click", closeAllModals);
});
document.querySelectorAll(".modal").forEach((m) => {
  m.addEventListener("click", (e) => {
    if (e.target === m) closeAllModals();
  });
});
document.addEventListener("keydown", (e) => {
  if (e.key === "Escape") closeAllModals();
});

document.getElementById("mc-yes").addEventListener("click", async () => {
  const fn = state.confirmAction;
  closeAllModals();
  if (fn) {
    try { await fn(); } catch (err) { toast(err.message, true); }
  }
});

// Upload team avatar
document.getElementById("mt-avatar-file").addEventListener("change", async (e) => {
  const file = e.target.files?.[0];
  if (!file) return;
  const fd = new FormData();
  fd.append("file", file);
  try {
    const res = await api("/api/uploads/team-avatar", { method: "POST", body: fd });
    setTeamPreview(res.avatar_url, document.getElementById("mt-tag").value || "КБТ");
    toast("Фото загружено");
  } catch (err) {
    toast(err.message, true);
  } finally {
    e.target.value = "";
  }
});

document.getElementById("mt-avatar-clear").addEventListener("click", () => {
  setTeamPreview("", document.getElementById("mt-tag").value || "КБТ");
});

document.getElementById("form-player").addEventListener("submit", async (e) => {
  e.preventDefault();
  const fd = new FormData(e.target);
  const st = fd.get("availability_status") || "looking";
  try {
    await api("/api/esports/players", {
      method: "POST",
      body: JSON.stringify({
        game_id: Number(fd.get("game_id")),
        nickname: fd.get("nickname"),
        rank_text: fd.get("rank_text"),
        role_text: fd.get("role_text"),
        contact: fd.get("contact"),
        bio: fd.get("bio"),
        availability_status: st,
        looking_for_team: st !== "not_looking",
      }),
    });
    closeAllModals();
    toast("Анкета сохранена");
    loadEsports();
  } catch (err) { toast(err.message, true); }
});

document.getElementById("form-team").addEventListener("submit", async (e) => {
  e.preventDefault();
  const teamId = document.getElementById("mt-id").value.trim();
  const payload = {
    name: document.getElementById("mt-name").value,
    tag: document.getElementById("mt-tag").value,
    needed_roles: document.getElementById("mt-roles").value,
    max_members: Number(document.getElementById("mt-max").value || 5),
    contact: document.getElementById("mt-contact").value,
    description: document.getElementById("mt-desc").value,
    avatar_url: document.getElementById("mt-avatar-url").value,
  };
  try {
    if (teamId) {
      await api(`/api/esports/teams/${teamId}`, { method: "PUT", body: JSON.stringify(payload) });
      toast("Команда обновлена");
    } else {
      payload.game_id = Number(document.getElementById("mt-game").value);
      payload.captain_nickname = document.getElementById("mt-capnick").value;
      await api("/api/esports/teams", { method: "POST", body: JSON.stringify(payload) });
      toast("Команда создана");
    }
    closeAllModals();
    loadEsports();
  } catch (err) { toast(err.message, true); }
});

document.getElementById("form-apply").addEventListener("submit", async (e) => {
  e.preventDefault();
  const tid = document.getElementById("ma-team-id").value;
  const msg = document.getElementById("ma-message").value;
  try {
    await api(`/api/esports/teams/${tid}/apply`, {
      method: "POST",
      body: JSON.stringify({ message: msg }),
    });
    closeAllModals();
    toast("Заявка отправлена");
    loadEsports();
  } catch (err) { toast(err.message, true); }
});

document.getElementById("sch-campus").addEventListener("change", async () => { await refreshDirectory(); loadSchedule(); });
document.getElementById("sch-date").addEventListener("change", loadSchedule);
document.getElementById("sch-search").addEventListener("change", loadSchedule);

document.querySelectorAll(".ios-switch input").forEach((inp) => {
  inp.addEventListener("change", () => haptic("select"));
});

document.getElementById("btn-save-notifs").addEventListener("click", async () => {
  try {
    await api("/api/notifications", {
      method: "PUT",
      body: JSON.stringify({
        morning_enabled: document.getElementById("ntf-morning-on").checked,
        morning_time: document.getElementById("ntf-morning-time").value || "07:30",
        evening_enabled: document.getElementById("ntf-evening-on").checked,
        evening_time: document.getElementById("ntf-evening-time").value || "20:00",
        next_lesson_enabled: document.getElementById("ntf-next-on").checked,
        before_each_min: Number(document.getElementById("ntf-before-each").value || 0),
        changes_enabled: document.getElementById("ntf-changes-on").checked,
        first_lesson_alert_min: Number(document.getElementById("ntf-lead").value || 0),
        notify_empty_morning: document.getElementById("ntf-empty-on").checked,
      }),
    });
    toast("Сохранено");
  } catch (err) { toast(err.message, true); }
});

init();
