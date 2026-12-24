// cap_rows.js — in ra nhu cầu vốn theo năm của từng dự án (JSON), chạy ĐÚNG hàm _capRows() của trang đã dựng
// để nơi khác (eco_commentary.py) không phải ước lại bằng công thức riêng.   node cap_rows.js [built.html]
const fs = require('fs'), vm = require('vm'), path = require('path');
const html = fs.readFileSync(process.argv[2] || path.join(__dirname, 'vn-infra-tracker.built.html'), 'utf8');
const js = [...html.matchAll(/<script>([\s\S]*?)<\/script>/g)].map(m => m[1]).find(s => s.includes('function _capRows('));
if (!js) throw new Error('không thấy _capRows trong trang đã dựng');
const end = js.lastIndexOf('\nrender();');            // chỉ nạp dữ liệu + hàm, không vẽ trang
if (end < 0) throw new Error('không thấy lệnh render() cuối trang');
const stub = new Proxy(function () {}, {               // DOM/Leaflet giả: gọi gì cũng được, không làm gì
  get: (t, k) => k === Symbol.toPrimitive ? () => '' : k === Symbol.iterator ? function* () {} : k === 'length' ? 0 : k === 'forEach' ? () => {} : stub,
  set: () => true, apply: () => stub, construct: () => stub,
});
const box = { console: { log() {}, warn() {}, error() {} }, document: stub, L: stub, localStorage: stub, location: { hash: '', search: '', href: '' },
  navigator: { userAgent: '' }, setTimeout() {}, setInterval() {}, requestAnimationFrame() {}, addEventListener() {}, matchMedia: () => stub,
  innerWidth: 1200, innerHeight: 800, URLSearchParams, URL, Intl };
box.window = box; box.out = null;
vm.runInNewContext(js.slice(0, end) + `
;out = JSON.stringify({years: FX_Y, base_ecos: CAPEX_MODEL.base_ecos || [], rows: _capRows().map(r => ({id: r.p ? r.p.id : null, name: r.name, ecos: r.ecos, state: r.state,
  town: r.town, src: r.src, T: r.T, y: r.y, out: r.out, unk: r.unk, basis: r.basis, end: r.end}))});`, box, { filename: 'page.js' });
process.stdout.write(box.out);
