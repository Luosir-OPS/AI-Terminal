
const { spawn } = require('child_process');
const p = spawn('.venv/Scripts/python.exe', ['--version'], { stdio: 'inherit' });
p.on('error', (e) => console.log('NODE-SPAWN-ERR:', e.message));
p.on('exit', (code) => console.log('exit:', code));
setTimeout(() => { console.log('timeout guard'); process.exit(0); }, 8000);
