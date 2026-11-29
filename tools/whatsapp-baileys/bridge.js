// Marjio WhatsApp koprusu — Baileys Node koprusu.
// Python tarafı (core/wa_bridge.py) bu süreci yönetir:
//   stdout → JSON-lines olay akışı (qr/ready/disconnected/message)
//   stdin  → JSON-lines komutlar (send/logout)
// Baileys oturum dosyaları ./auth/ altında saklanır.

const path = require("path");
const fs = require("fs");
const readline = require("readline");
const {
  default: makeWASocket,
  useMultiFileAuthState,
  fetchLatestBaileysVersion,
  DisconnectReason,
  makeCacheableSignalKeyStore,
  jidNormalizedUser,
} = require("@whiskeysockets/baileys");
const pino = require("pino");

const AUTH_DIR = path.join(__dirname, "auth");
const log = pino({ level: process.env.WA_LOG || "silent" });

function emit(obj) {
  process.stdout.write(JSON.stringify(obj) + "\n");
}

const digits = (s) => String(s || "").replace(/\D/g, "");
const toJid = (num) => {
  const d = digits(num);
  return d.endsWith("@s.whatsapp.net") ? d : `${d}@s.whatsapp.net`;
};
const fromJid = (jid) =>
  String(jid || "").split("@")[0].split(":")[0];

let sock = null;
let qrTimer = null;

async function start() {
  const { state, saveCreds } = await useMultiFileAuthState(AUTH_DIR);
  const { version } = await fetchLatestBaileysVersion();
  sock = makeWASocket({
    version,
    auth: {
      creds: state.creds,
      keys: makeCacheableSignalKeyStore(state.keys, log),
    },
    logger: log,
    printQRInTerminal: false,
    browser: ["Marjio", "Chrome", "1.0"],
    markOnlineOnConnect: false,
  });

  sock.ev.on("creds.update", saveCreds);

  sock.ev.on("connection.update", (u) => {
    const { connection, lastDisconnect, qr } = u;
    if (qr) {
      if (qrTimer) clearTimeout(qrTimer);
      // QR'lar ~20sn'de bir yenilenir; her yeniyi ilet
      emit({ type: "qr", data: qr });
      qrTimer = setTimeout(() => emit({ type: "qr_stale" }), 25000);
    }
    if (connection === "open") {
      if (qrTimer) clearTimeout(qrTimer);
      const me = jidNormalizedUser(sock.user?.id || "");
      emit({ type: "ready", phone: fromJid(me) });
    }
    if (connection === "close") {
      const code = lastDisconnect?.error?.output?.statusCode;
      emit({ type: "disconnected", code });
      if (code !== DisconnectReason.loggedOut) {
        // geçici kopma — 3sn sonra yeniden bağlan
        setTimeout(start, 3000);
      }
    }
  });

  sock.ev.on("messages.upsert", ({ messages, type }) => {
    if (type !== "notify") return;
    for (const m of messages) {
      const jid = m.key?.remoteJid || "";
      // kendi/grouplar/status yayınları elenir
      if (!jid.endsWith("@s.whatsapp.net") || m.key?.fromMe) continue;
      const text =
        m.message?.conversation ||
        m.message?.extendedTextMessage?.text ||
        "";
      if (!text.trim()) {
        emit({ type: "message_nontext", from: fromJid(jid),
               id: m.key?.id });
        continue;
      }
      emit({ type: "message", from: fromJid(jid),
             text: text.trim().slice(0, 4000), id: m.key?.id || "" });
    }
  });
}

// stdin komutları — Python tarafı yazar
const rl = readline.createInterface({ input: process.stdin });
rl.on("line", async (line) => {
  let cmd;
  try { cmd = JSON.parse(line); } catch { return; }
  try {
    if (cmd.cmd === "send" && sock) {
      await sock.sendMessage(toJid(cmd.to), { text: String(cmd.text || "") });
      emit({ type: "sent", to: digits(cmd.to) });
    } else if (cmd.cmd === "logout") {
      try { await sock?.logout(); } catch {}
      emit({ type: "logout" });
      process.exit(0);
    } else if (cmd.cmd === "presence" && sock) {
      // "yazıyor…" varlığı — mesaj gönderilince WhatsApp kendisi kapatır
      await sock.sendPresenceUpdate("composing", toJid(cmd.to));
    } else if (cmd.cmd === "status") {
      emit({ type: "status", connected: !!sock?.user,
             phone: fromJid(sock?.user?.id || "") });
    }
  } catch (e) {
    emit({ type: "error", error: String(e).slice(0, 300) });
  }
});

process.on("SIGTERM", () => process.exit(0));
process.on("uncaughtException", (e) => {
  emit({ type: "error", error: String(e).slice(0, 300) });
});

start().catch((e) => {
  emit({ type: "error", error: String(e).slice(0, 300) });
  process.exit(1);
});
