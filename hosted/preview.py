"""Write a portable read-only preview of the same inline comparison components."""
import json
import sys
from pathlib import Path


def write(destination):
    public=Path(__file__).parent/'public'
    style=(public/'comparisons.css').read_text()
    script=(public/'comparisons.js').read_text()
    data=json.loads((public.parent/'snapshot.json').read_text())
    script += (
        "\nconst dailyRows="
        + json.dumps(data["comparisons"], allow_nan=False).replace("<", r"\u003c")
        + ";\n"
    )
    page = (
        '<!doctype html><html lang="en"><meta charset="utf-8"><meta name="viewport" '
        'content="width=device-width,initial-scale=1">\n'
        '<title>FoMo · Pricing review</title><style>\n'
        '*{box-sizing:border-box}body{margin:0;background:#eff4f8;font:15px/1.45 '
        'system-ui,sans-serif;color:#112840}\n'
        'main{max-width:1050px;margin:26px auto;padding:0 16px}\n'
        'header{background:#10263d;color:white;padding:24px 28px;border-radius:15px}\n'
        'header small{color:#80e4cf;letter-spacing:.11em;font-weight:650}\n'
        'h1{font-size:27px;letter-spacing:-.7px;margin:8px 0}header p{color:#c7d8e6;'
        'margin:5px 0}\n'
        'nav{display:flex;flex-wrap:wrap;gap:7px;margin-top:18px}\n'
        'button{border-radius:8px;background:white;border:1px solid #cedce4;'
        'color:#24465d;font:inherit;font-size:14px;font-weight:600;padding:9px 14px;'
        'cursor:pointer}button[aria-pressed=true]{background:#00685d;color:white;'
        'border-color:#00685d}\n'
        'footer{font-size:13px;color:#516575;margin:18px 0}\n'
        '#comparison .change{margin:12px 0;background:#edf5fb;padding:12px;'
        'border-radius:10px;line-height:1.6}\n'
        '@media(max-width:500px){header{padding:18px}main{padding:0 10px;'
        'margin-top:10px}button{font-size:13px;padding:7px 10px}}\n'
        + style
        + '</style>\n'
        '<main><header><small>FOMO &nbsp; / &nbsp; EQUITY '
        'DERIVATIVES</small><h1>Pricing review · __DAY__</h1>\n'
        '<p>Select a product for its closing marks, model inputs and '
        'sources.</p></header>\n'
        '<nav aria-label="Product"></nav><div id="comparison" '
        'aria-live="polite"></div>\n'
        '<footer>Read-only preview · Daily output frozen at export. A proxy measures a '
        'different payoff or market. Model-only rows have no matched price. Source '
        'pages can roll forward. The Render package includes the editable '
        'tickets.</footer></main><script>\n'
        'const $=id=>document.getElementById(id);\n'
        + script
        + '\n'
        "const names={european:'European',american:'American',asian:'Asian',"
        "autocallable:'Autocallable',variance:'Variance swap',digital:'Binary',"
        "barrier:'Barrier',basket:'Basket',lookback:'Lookback'};\n"
        "const nav=document.querySelector('nav');\n"
        'function draw(key){\n'
        ' showSession(key,dailyRows,dailyRows[key].date,false);\n'
        " for(const b of nav.children)b.setAttribute('aria-pressed',"
        'String(b.dataset.key===key));\n'
        " document.querySelector('#comparison details').open=true;\n"
        '}\n'
        'for(const [key,title] of Object.entries(names)){\n'
        " const button=document.createElement('button');button.textContent=title;"
        'button.dataset.key=key;button.onclick=()=>draw(key);nav.append(button);\n'
        '}\n'
        "draw('european');\n"
        '</script></html>'
    )
    Path(destination).write_text(page.replace('__DAY__',data['date']),encoding='utf8')

if __name__=='__main__':
    write(sys.argv[1])
