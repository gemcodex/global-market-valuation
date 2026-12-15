import { next } from "@vercel/functions";
import { createHash, createHmac, timingSafeEqual } from "node:crypto";

const COOKIE_NAME = "gemcodex_auth";
const TOKEN_CONTEXT = "gemcodex-private-v1";
const COOKIE_MAX_AGE = 31536000; // 1 year

function sha256Bytes(value) {
  return createHash("sha256").update(String(value ?? ""), "utf8").digest();
}

function safeEqualStrings(a, b) {
  return timingSafeEqual(sha256Bytes(a), sha256Bytes(b));
}

function computeAuthToken(password) {
  return createHmac("sha256", String(password)).update(TOKEN_CONTEXT).digest("hex");
}

function sanitizeNext(raw) {
  if (typeof raw !== "string" || !raw) return "/";
  if (
    !raw.startsWith("/") ||
    raw.startsWith("//") ||
    raw.startsWith("/\\") ||
    raw.startsWith("/__auth")
  ) {
    return "/";
  }
  return raw;
}

function escapeHtml(str) {
  return String(str)
    .replace(/&/g, "&amp;")
    .replace(/</g, "&lt;")
    .replace(/>/g, "&gt;")
    .replace(/"/g, "&quot;")
    .replace(/'/g, "&#39;");
}

function getCookie(cookieHeader, name) {
  if (!cookieHeader) return "";
  const parts = cookieHeader.split(";");
  for (const part of parts) {
    const eq = part.indexOf("=");
    if (eq === -1) continue;
    if (part.slice(0, eq).trim() === name) {
      const rawVal = part.slice(eq + 1).trim();
      try {
        return decodeURIComponent(rawVal);
      } catch {
        return rawVal;
      }
    }
  }
  return "";
}

function isHttpsRequest(request, url) {
  const fwdProto = (request.headers.get("x-forwarded-proto") || "").toLowerCase();
  return url.protocol === "https:" || fwdProto === "https";
}

function buildCookieHeader(value, maxAge, isHttps) {
  let header = `${COOKIE_NAME}=${value}; Path=/; HttpOnly; SameSite=Lax; Max-Age=${maxAge}`;
  if (isHttps) header += "; Secure";
  return header;
}

function renderShell({ title, body }) {
  return `<!DOCTYPE html>
<html lang="zh-Hant-HK">
<head>
  <meta charset="UTF-8" />
  <meta name="viewport" content="width=device-width, initial-scale=1.0, viewport-fit=cover" />
  <title>${escapeHtml(title)}</title>
  <meta name="apple-mobile-web-app-capable" content="yes" />
  <meta name="apple-mobile-web-app-status-bar-style" content="black-translucent" />
  <meta name="apple-mobile-web-app-title" content="全球估值" />
  <meta name="theme-color" content="#0f2942" />
  <meta name="robots" content="noindex, nofollow" />
  <link rel="manifest" href="/manifest.json" />
  <link rel="apple-touch-icon" href="/icon.svg" />
  <link rel="icon" type="image/svg+xml" href="/icon.svg" />
  <style>
    :root { color-scheme: dark; }
    * { box-sizing: border-box; }
    body {
      margin: 0;
      min-height: 100dvh;
      display: flex;
      align-items: center;
      justify-content: center;
      padding: max(20px, env(safe-area-inset-top)) 20px max(24px, env(safe-area-inset-bottom));
      background: radial-gradient(circle at top, #173a5e 0%, #091524 68%);
      color: #f1f5f9;
      font-family: -apple-system, BlinkMacSystemFont, "SF Pro Text", "PingFang HK", "Noto Sans TC", sans-serif;
    }
    .card {
      width: 100%;
      max-width: 400px;
      background: rgba(15, 31, 51, 0.92);
      border: 1px solid rgba(148, 163, 184, 0.24);
      border-radius: 20px;
      padding: 28px 24px;
      box-shadow: 0 24px 48px rgba(0, 0, 0, 0.45);
    }
    .badge {
      display: inline-block;
      padding: 4px 10px;
      border-radius: 999px;
      background: rgba(56, 189, 248, 0.16);
      color: #7dd3fc;
      font-size: 12px;
      font-weight: 600;
      margin-bottom: 12px;
    }
    h1 {
      margin: 0 0 8px;
      font-size: 22px;
      line-height: 1.3;
    }
    p {
      margin: 0 0 18px;
      font-size: 14px;
      line-height: 1.55;
      color: #cbd5e1;
    }
    .err {
      margin: 0 0 14px;
      padding: 10px 12px;
      border-radius: 10px;
      background: rgba(239, 68, 68, 0.18);
      border: 1px solid rgba(248, 113, 113, 0.45);
      color: #fecaca;
      font-size: 13.5px;
    }
    label {
      display: block;
      margin-bottom: 6px;
      font-size: 13px;
      color: #94a3b8;
    }
    input[type="password"] {
      width: 100%;
      padding: 13px 14px;
      border-radius: 12px;
      border: 1px solid rgba(148, 163, 184, 0.35);
      background: #0b1829;
      color: #ffffff;
      font-size: 16px;
      outline: none;
      margin-bottom: 16px;
    }
    input[type="password"]:focus {
      border-color: #38bdf8;
      box-shadow: 0 0 0 3px rgba(56, 189, 248, 0.2);
    }
    button {
      width: 100%;
      display: inline-block;
      text-align: center;
      padding: 13px 16px;
      border: 0;
      border-radius: 12px;
      font-size: 15.5px;
      font-weight: 600;
      cursor: pointer;
      background: linear-gradient(135deg, #0284c7, #10b981);
      color: #ffffff;
    }
    code {
      padding: 2px 6px;
      border-radius: 6px;
      background: rgba(148, 163, 184, 0.18);
      font-size: 13px;
    }
  </style>
</head>
<body>
  <main class="card">
    ${body}
  </main>
</body>
</html>`;
}

function renderLoginHtml(nextPath, errorMsg = "") {
  const safeNext = sanitizeNext(nextPath);
  const errHtml = errorMsg ? `<div class="err">${escapeHtml(errorMsg)}</div>` : "";
  return renderShell({
    title: "私人驗證｜全球股市各大指數估值總控台",
    body: `
      <span class="badge">Private Access</span>
      <h1>全球股市各大指數估值總控台</h1>
      <p>此估值研究總控台已設為私人瀏覽。請輸入你的存取密碼以於此裝置解鎖。</p>
      ${errHtml}
      <form method="post" action="/__auth/login">
        <input type="hidden" name="next" value="${escapeHtml(safeNext)}" />
        <label for="access-pw">私人存取密碼</label>
        <input id="access-pw" type="password" name="password" autocomplete="current-password" placeholder="輸入私人存取密碼" required autofocus />
        <button type="submit">解鎖進入（記住此裝置一年）</button>
      </form>
    `,
  });
}

function renderMissingEnvHtml() {
  return renderShell({
    title: "尚未設定存取密碼｜全球股市各大指數估值總控台",
    body: `
      <span class="badge">503 未完成設定</span>
      <h1>尚未設定私人存取密碼</h1>
      <p>為確保全球指數估值模型及 Excel 底稿不會對外公開，系統於設定密碼前已自動鎖定存取。</p>
      <p>請於 Vercel 專案 <strong>Settings → Environment Variables</strong> 新增 <code>ACCESS_PASSWORD</code>，設定你自訂的密碼後按 <strong>Redeploy</strong> 即可啟用。</p>
    `,
  });
}

export default async function middleware(request) {
  const url = new URL(request.url);
  const path = url.pathname;

  // Keep manifest and Home Screen icon accessible so iOS PWA icon generation always works
  if (path === "/manifest.json" || path === "/icon.svg") {
    return next();
  }

  const isHttps = isHttpsRequest(request, url);

  if (path === "/__auth/logout") {
    return new Response(null, {
      status: 303,
      headers: {
        Location: "/",
        "Set-Cookie": buildCookieHeader("", 0, isHttps),
        "Cache-Control": "private, no-store",
      },
    });
  }

  const accessPassword = process.env.ACCESS_PASSWORD || "";
  if (!accessPassword) {
    if (process.env.VERCEL) {
      return new Response(renderMissingEnvHtml(), {
        status: 503,
        headers: {
          "Content-Type": "text/html; charset=utf-8",
          "Cache-Control": "private, no-store",
        },
      });
    }
    return next();
  }

  const expectedToken = computeAuthToken(accessPassword);

  if (path === "/__auth/login") {
    if (request.method !== "POST") {
      return new Response(null, {
        status: 303,
        headers: {
          Location: "/",
          "Cache-Control": "private, no-store",
        },
      });
    }
    const rawBody = await request.text();
    const form = new URLSearchParams(rawBody);
    const submitted = form.get("password") || "";
    const safeNext = sanitizeNext(form.get("next") || "/");

    if (safeEqualStrings(submitted, accessPassword)) {
      return new Response(null, {
        status: 303,
        headers: {
          Location: safeNext,
          "Set-Cookie": buildCookieHeader(expectedToken, COOKIE_MAX_AGE, isHttps),
          "Cache-Control": "private, no-store",
        },
      });
    }

    return new Response(renderLoginHtml(safeNext, "密碼不正確，請重新輸入。"), {
      status: 401,
      headers: {
        "Content-Type": "text/html; charset=utf-8",
        "Cache-Control": "private, no-store",
      },
    });
  }

  const cookieVal = getCookie(request.headers.get("cookie") || "", COOKIE_NAME);
  if (cookieVal && safeEqualStrings(cookieVal, expectedToken)) {
    return next({
      headers: {
        "Cache-Control": "private, no-store",
      },
    });
  }

  const accept = (request.headers.get("accept") || "").toLowerCase();
  if (path.endsWith(".json") || accept.includes("application/json")) {
    return new Response(JSON.stringify({ detail: "Unauthorized" }), {
      status: 401,
      headers: {
        "Content-Type": "application/json; charset=utf-8",
        "Cache-Control": "private, no-store",
      },
    });
  }

  return new Response(renderLoginHtml(path + url.search), {
    status: 401,
    headers: {
      "Content-Type": "text/html; charset=utf-8",
      "Cache-Control": "private, no-store",
    },
  });
}
