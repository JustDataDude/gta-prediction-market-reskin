"""Embed the local artwork and theme without changing dashboard server routes."""
from pathlib import Path
import base64
import re
import json
from PIL import Image

ROOT = Path(__file__).resolve().parent.parent
assets = ROOT / 'assets'
Image.open(assets / 'vice-sunset.png').convert('RGB').save(assets / 'vice-sunset.webp', quality=85)
page = (ROOT / 'dashboard.html').read_text(encoding='utf-8')
# Remove the previous full-page embedded artwork; the new art lives in one variable.
page = re.sub(r'    url\("data:image/jpeg;base64,[^"\n]+"\) center / cover fixed no-repeat,\n', '', page)
page = re.sub(r'\n<style id="vice-theme">.*?</style>\n', '\n', page, flags=re.S)
page = re.sub(r'\n<script id="vice-fx">.*?</script>\n', '\n', page, flags=re.S)
page = re.sub(r'\n<script id="vice-studio">.*?</script>\n', '\n', page, flags=re.S)
art = base64.b64encode((assets / 'vice-sunset.webp').read_bytes()).decode('ascii')
theme = (assets / 'vice-theme.css').read_text(encoding='utf-8')
theme += '\n' + (assets / 'vice-motion.css').read_text(encoding='utf-8')
theme += '\n' + (assets / 'vice-studio.css').read_text(encoding='utf-8')
style = '\n<style id="vice-theme">\n:root { --vice-art: url("data:image/webp;base64,' + art + '"); }\n' + theme + '\n</style>\n'
page = page.replace('</head>', style + '</head>')
media = {kind: 'data:image/gif;base64,' + base64.b64encode((assets / ('vice-' + kind + '.gif')).read_bytes()).decode('ascii') for kind in ['win', 'loss']}
script = '\n<script id="vice-fx">\nwindow.VICE_MEDIA=' + json.dumps(media) + ';\n' + (assets / 'vice-fx.js').read_text(encoding='utf-8') + '\n</script>\n'
page = page.replace('</head>', script + '</head>')
studio = '\n'.join((assets / name).read_text(encoding='utf-8') for name in ['vice-studio-core.js','vice-radio.js','vice-studio.js'])
page = page.replace('</head>', '\n<script id="vice-studio">\n' + studio + '\n</script>\n</head>')
(ROOT / 'dashboard.html').write_text(page, encoding='utf-8')
print('Embedded artwork and theme:', len(page), 'characters')
