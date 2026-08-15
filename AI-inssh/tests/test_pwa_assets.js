// PWA 资源一致性测试：SW 缓存清单 vs index.html 实际引用
'use strict';
const fs = require('fs');
const path = require('path');

const root = path.join(__dirname, '..', 'frontend');
const sw = fs.readFileSync(path.join(root, 'service-worker.js'), 'utf-8');
const html = fs.readFileSync(path.join(root, 'index.html'), 'utf-8');

let pass = 0, fail = 0;
const check = (name, cond) => {
  if (cond) { pass++; console.log(`  ✔ ${name}`); }
  else { fail++; console.log(`  ✘ ${name}`); }
};

// 1. manifest.json 字段完整
const manifest = JSON.parse(fs.readFileSync(path.join(root, 'manifest.json'), 'utf-8'));
check('manifest name=AI运维终端', manifest.name === 'AI运维终端');
check('manifest short_name=AIOps', manifest.short_name === 'AIOps');
check('manifest display=standalone', manifest.display === 'standalone');
check('manifest orientation=landscape', manifest.orientation === 'landscape');
check('manifest theme_color=#3b82f6', manifest.theme_color === '#3b82f6');
check('manifest background_color=#0a0f1a', manifest.background_color === '#0a0f1a');
check('manifest start_url=/', manifest.start_url === '/');
check('manifest 有 192px 图标', manifest.icons.some(i => i.sizes === '192x192'));
check('manifest 有 512px 图标', manifest.icons.some(i => i.sizes === '512x512'));
check('manifest 有 maskable 图标', manifest.icons.some(i => i.purpose === 'maskable'));

// 2. 图标文件存在且为 PNG
for (const f of ['icon-192.png', 'icon-512.png']) {
  const p = path.join(root, 'icons', f);
  const exists = fs.existsSync(p);
  check(`icons/${f} 存在`, exists);
  if (exists) {
    const buf = fs.readFileSync(p);
    const sigOk = buf.slice(0, 8).equals(Buffer.from([0x89,0x50,0x4E,0x47,0x0D,0x0A,0x1A,0x0A]));
    check(`icons/${f} 是合法 PNG`, sigOk);
  }
}

// 3. SW 清单中的核心资源在磁盘上存在
const assets = [...sw.matchAll(/'\.\/([^']+)'/g)].map(m => m[1]);
check('SW 缓存清单非空', assets.length > 0);
for (const a of assets) {
  const p = path.join(root, a);
  if (fs.existsSync(p)) pass++;
  else { fail++; console.log(`  ✘ SW 清单资源缺失: ${a}`); }
}

// 4. index.html 引用的资源与 SW 清单一致（JS/CSS）
const htmlRefs = [...html.matchAll(/src="([^"]+.js[^"]*)"|href="([^"]+.css[^"]*)"/g)]
  .map(m => m[1] || m[2])
  .map(u => u.split('?')[0].replace(/^\.\//, '').replace(/^\//, ''));
for (const ref of htmlRefs) {
  const normalized = ref.replace(/^\.\//, '');
  const inSw = assets.includes(normalized);
  check(`index.html 引用 ${ref} 在 SW 清单中`, inSw);
}

// 5. SW 不拦截 API
check('SW 不拦截 /api/', sw.includes("url.pathname.startsWith('/api/')"));

// 6. HTML 包含 PWA 注入
check('HTML 有 manifest link', html.includes('<link rel="manifest" href="/manifest.json">'));
check('HTML 有 theme-color', html.includes('<meta name="theme-color" content="#3b82f6">'));
check('HTML 有 SW 注册', html.includes("navigator.serviceWorker.register('/service-worker.js')"));

console.log(`\n结果: ${pass} 通过 / ${fail} 失败`);
process.exit(fail ? 1 : 0);
