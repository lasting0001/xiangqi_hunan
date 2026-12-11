// Pikafish WASM bridge: JSON-lines on stdin -> JSON-lines on stdout.
// Protocol: in  {"cmd":"uci\n"}   out {"lines":["id name ...","uciok",...]}
//           in  {"quit":true}     out {"bye":true}
// Engine assets are fetched once by tools/pikafish_match.py --setup.

const fs = require('fs');
const path = require('path');
const readline = require('readline');

const dir = process.argv[2];
if (!dir) {
  console.error('usage: node pikafish_bridge.js <asset-dir>');
  process.exit(2);
}

global.postMessage = function () {};
const Pikafish = require(path.join(dir, 'pikafishMiniWorker.js'));

function arrayBuffer(buf) {
  return buf.buffer.slice(buf.byteOffset, buf.byteOffset + buf.byteLength);
}

const wasmData = arrayBuffer(fs.readFileSync(path.join(dir, 'pikafishMiniWasm.bin')));
const nnueData = arrayBuffer(fs.readFileSync(path.join(dir, 'pikafish.data')));
const lines = [];

const mod = {
  wasmData,
  pikafishData: nnueData,
  print: function () {},
  printErr: function () {},
  getPreloadedPackage: function (p) {
    return String(p).endsWith('wasm') ? wasmData : nnueData;
  },
  instantiateWasm: function (imports, cb) {
    return WebAssembly.instantiate(wasmData, imports).then(function (r) { cb(r.instance); });
  },
  read_stdout: function (line) { lines.push(String(line)); },
};

Pikafish(mod).then(function (engine) {
  process.stdout.write(JSON.stringify({ ready: true }) + '\n');
  const rl = readline.createInterface({ input: process.stdin, terminal: false });
  rl.on('line', function (raw) {
    let req;
    try { req = JSON.parse(raw); } catch (e) { return; }
    if (req.quit) {
      process.stdout.write(JSON.stringify({ bye: true }) + '\n');
      rl.close();
      return;
    }
    lines.length = 0;
    engine.send_command(req.cmd);
    process.stdout.write(JSON.stringify({ lines: lines.slice() }) + '\n');
  });
}).catch(function (e) {
  console.error('engine init failed: ' + e.message);
  process.exit(1);
});
