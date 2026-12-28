const fs = require('fs');
const path = require('path');

const manifestPath = path.join(
  __dirname,
  '..',
  'jupyter_ai_notebook',
  'labextension',
  'package.json'
);

if (!fs.existsSync(manifestPath)) {
  console.error('Manifest not found:', manifestPath);
  process.exit(1);
}

const pkg = JSON.parse(fs.readFileSync(manifestPath, 'utf8'));
if (pkg.jupyterlab && pkg.jupyterlab._build && typeof pkg.jupyterlab._build.load === 'string') {
  pkg.jupyterlab._build.load = pkg.jupyterlab._build.load.replace(/\\/g, '/');
}

fs.writeFileSync(manifestPath, JSON.stringify(pkg, null, 2) + '\n', 'utf8');
console.log('Normalized labextension _build.load to:', pkg.jupyterlab?._build?.load);
