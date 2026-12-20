import fs from 'node:fs';
import path from 'node:path';
import { describe, it, expect, beforeEach } from 'vitest';

const ROOT_DIR = path.resolve(__dirname, '../..');
const INDEX_HTML_PATH = path.join(ROOT_DIR, 'index.html');
const THEME_INIT_PATH = path.join(ROOT_DIR, 'public/theme-init.js');
const VERCEL_JSON_PATH = path.resolve(ROOT_DIR, '../vercel.json');
const NGINX_CONF_PATH = path.join(ROOT_DIR, 'nginx.conf');

describe('CSP & Theme Initialization Script', () => {
  beforeEach(() => {
    localStorage.clear();
    document.documentElement.classList.remove('dark');
  });

  it('uses external /theme-init.js without inline scripts and aligns with strict script-src self CSP', () => {
    const html = fs.readFileSync(INDEX_HTML_PATH, 'utf-8');
    expect(html).toContain('<script src="/theme-init.js"></script>');

    // Ensure no inline <script> blocks remain (every <script must carry a src= attribute)
    const scriptTags = html.match(/<script\b[^>]*>/gi) || [];
    expect(scriptTags.length).toBeGreaterThan(0);
    for (const tag of scriptTags) {
      expect(tag).toMatch(/\bsrc\s*=/i);
    }

    const vercelConfig = JSON.parse(fs.readFileSync(VERCEL_JSON_PATH, 'utf-8'));
    const cspHeader = vercelConfig.headers[0].headers.find((h) => h.key === 'Content-Security-Policy');
    const scriptSrc = cspHeader.value
      .split(';')
      .map((s) => s.trim())
      .find((s) => s.startsWith('script-src'));
    expect(scriptSrc).toBe("script-src 'self'");

    const nginxConf = fs.readFileSync(NGINX_CONF_PATH, 'utf-8');
    expect(nginxConf).toContain("script-src 'self';");
  });

  it('initializes light/dark theme from localStorage and matchMedia before first paint', () => {
    const scriptSource = fs.readFileSync(THEME_INIT_PATH, 'utf-8');
    const runInit = new Function(scriptSource);

    // Explicit dark preference
    localStorage.setItem('nexavault_theme', 'dark');
    runInit();
    expect(document.documentElement.classList.contains('dark')).toBe(true);

    // Explicit light preference
    localStorage.setItem('nexavault_theme', 'light');
    runInit();
    expect(document.documentElement.classList.contains('dark')).toBe(false);

    // Fallback to matchMedia prefers-color-scheme: dark
    localStorage.removeItem('nexavault_theme');
    window.matchMedia = () => ({ matches: true });
    runInit();
    expect(document.documentElement.classList.contains('dark')).toBe(true);

    window.matchMedia = () => ({ matches: false });
    runInit();
    expect(document.documentElement.classList.contains('dark')).toBe(false);
  });
});
