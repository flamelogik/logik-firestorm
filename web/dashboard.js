// ===========================================================================
// API
// ===========================================================================
// The bridge token arrives in the URL fragment (Logik Firestorm > Open Dashboard in
// Flame). Keep it for later visits and take it out of the address bar.
let bridgeToken = null;
try { bridgeToken = localStorage.getItem('firestormToken'); } catch {}
(function () {
    const m = location.hash.match(/^#token=([\w-]+)$/);
    if (!m) return;
    bridgeToken = m[1];
    try { localStorage.setItem('firestormToken', bridgeToken); } catch {}
    history.replaceState(null, '', location.pathname);
})();
let unauthorized = false;
// Where a user gets the token: Flame's menu here, the remote token from another machine.
const TOKEN_HINT = ['127.0.0.1', 'localhost'].includes(location.hostname)
    ? 'use Logik Firestorm > Open Dashboard in Flame'
    : 'open this address once with #token=<the remote token>';

function authHeaders(extra = {}) {
    return bridgeToken ? {...extra, 'Authorization': 'Bearer ' + bridgeToken} : extra;
}

function checkAuth(r) {
    unauthorized = r.status === 401;
    if (unauthorized) throw new Error('Not authorized: ' + TOKEN_HINT + '.');
}

async function api(action, params = {}) {
    const r = await fetch('/execute', {
        method: 'POST',
        // The person at the dashboard: allowed while Flame is handed over to the user
        headers: authHeaders({'Content-Type': 'application/json', 'X-Firestorm-Agent': 'user'}),
        body: JSON.stringify({action, params})
    });
    checkAuth(r);
    const d = await r.json();
    if (!d.ok) throw new Error(d.error || 'Unknown error');
    return d.result;
}

// ===========================================================================
// State
// ===========================================================================
let libraries = [];
let currentLibrary = null;   // library of the selected container in the Library Browser
let selectedClip = null;
let contextMenuData = null;

// ===========================================================================
// Status polling
// ===========================================================================
async function updateStatus() {
    try {
        // With the token, /status also says who holds Flame; without it, only that someone does
        const r = await fetch('/status', {headers: authHeaders()});
        const d = await r.json();
        document.getElementById('status-dot').className = unauthorized ? 'status-dot' : 'status-dot ok';
        document.getElementById('status-text').textContent = unauthorized
            ? 'Not authorized: ' + TOKEN_HINT
            : 'Port ' + d.port;
        showReadOnly(d.read_only);
        showLease(d.lease);
    } catch {
        document.getElementById('status-dot').className = 'status-dot';
        document.getElementById('status-text').textContent = 'Disconnected';
    }
}

// ===========================================================================
// Flame lease
// ===========================================================================
// While an agent holds the lease, changes made here are refused too. The person at the
// dashboard may end any lease. An older bridge has no `lease` in /status: the button stays hidden.
let leaseHolder = null;
function showLease(lease) {
    const b = document.getElementById('lease-btn');
    leaseHolder = lease && lease.holder ? lease.holder : null;
    b.style.display = leaseHolder ? '' : 'none';
    if (!leaseHolder) return;
    b.textContent = leaseHolder === 'user'
        ? 'Handed over to you: end'
        : 'Flame leased to ' + leaseHolder + ': release';
    b.title = (lease.purpose ? lease.purpose + '. ' : '') + (lease.seconds_left != null
        ? 'About ' + lease.seconds_left + ' s left. ' : '') + 'Click to end the lease.';
}

async function releaseLease() {
    if (!leaseHolder) return;
    const who = leaseHolder === 'user' ? 'the hand-over' : leaseHolder + "'s lease";
    if (!confirm('End ' + who + '? The agent is not stopped: its next change is simply allowed, '
                 + 'even if it is in the middle of a run of changes.')) return;
    try {
        await api('release_flame', {agent: leaseHolder});
        updateStatus();
    } catch (e) {
        alert('Could not end the lease: ' + e.message);
    }
}

// ===========================================================================
// Read-only switch
// ===========================================================================
// undefined means a bridge from before the switch existed: hide the button
function showReadOnly(on) {
    const b = document.getElementById('ro-toggle');
    b.style.display = on === undefined ? 'none' : '';
    b.className = on ? 'ro-toggle on' : 'ro-toggle';
    b.textContent = on ? 'Read-only' : 'Read-only: off';
    b.dataset.on = on ? '1' : '';
}

async function toggleReadOnly() {
    const enabled = !document.getElementById('ro-toggle').dataset.on;
    try {
        const r = await fetch('/read_only', {
            method: 'POST',
            headers: authHeaders({'Content-Type': 'application/json'}),
            body: JSON.stringify({enabled})
        });
        checkAuth(r);
        const d = await r.json();
        if (!d.ok) throw new Error(d.error || 'Unknown error');
        showReadOnly(d.read_only);
    } catch (e) {
        alert('Could not change read-only: ' + e.message);
    }
}

// ===========================================================================
// Project panel
// ===========================================================================
async function refreshProject() {
    try {
        const [proj, ws, desk, ver] = await Promise.all([
            api('get_project_details'),
            api('get_current_workspace'),
            api('get_current_desktop'),
            api('get_version'),
        ]);
        document.getElementById('status-project').textContent = proj.name;
        document.getElementById('status-version').textContent = 'Flame ' + ver.version;
        const body = document.getElementById('project-body');
        const kvs = [
            ['Project', proj.name], ['Nickname', proj.nickname],
            ['Description', proj.description || '\u2014'],
            ['Workspace', ws.name], ['Desktop', desk.name],
            ['Project Folder', proj.project_folder || '\u2014'],
            ['Media Folder', proj.media_folder || '\u2014'],
        ];
        body.innerHTML = kvs.map(([k,v]) =>
            '<div class="kv"><span class="kv-key">'+k+'</span><span class="kv-val" title="'+esc(v)+'">'+esc(v)+'</span></div>'
        ).join('');
    } catch (e) {
        document.getElementById('project-body').innerHTML = '<div class="empty">Error: '+esc(e.message)+'</div>';
    }
}

// ===========================================================================
// Batch panel (left sidebar)
// ===========================================================================
async function refreshBatch() {
    // Batch groups whose render picker is open, to open again after the list is rebuilt
    const open = [...document.querySelectorAll('#batch-body .batch-item')]
        .filter(item => item.nextElementSibling && !item.nextElementSibling.hidden)
        .map(item => item.dataset.batch);
    try {
        const groups = await api('get_batch_groups');
        const body = document.getElementById('batch-body');
        if (!groups.length) { body.innerHTML = '<div class="empty">No batch groups</div>'; return; }
        body.innerHTML = groups.map(g =>
            '<div class="batch-item" data-batch="'+esc(g.name)+'">' +
                '<span class="batch-name batch-toggle" title="Choose which Render and Write File nodes to render">' +
                    '<span class="disc">&#9654;</span> '+esc(g.name)+'</span>' +
                '<div class="batch-btns">' +
                    '<button class="btn" onclick="openBatch(\''+esc(g.name)+'\')">Open</button>' +
                    '<button class="btn" onclick="renderBatch(\''+esc(g.name)+'\')" title="Render every active Render and Write File node">Render All</button>' +
                '</div>' +
            '</div>' +
            '<div class="render-picker" hidden></div>'
        ).join('');
        body.querySelectorAll('.batch-item').forEach(item => {
            if (open.includes(item.dataset.batch)) toggleRenderPicker(item);
        });
    } catch (e) {
        document.getElementById('batch-body').innerHTML = '<div class="empty">Error: '+esc(e.message)+'</div>';
    }
}

async function openBatch(name) {
    try { await api('open_batch_group', {name}); } catch (e) { alert('Error: ' + e.message); }
}

async function renderBatch(name) {
    if (!confirm('Render every active Render and Write File node in "' + name + '"?')) return;
    try { await api('render_batch_group', {name}); } catch (e) { alert('Error: ' + e.message); }
}

// ===========================================================================
// Render picker: choose which Render and Write File nodes to render
// ===========================================================================
// Click a batch group's name to list its Render and Write File nodes. Ticked
// nodes render; the bridge bypasses the rest for that render and restores every
// node's Bypass afterwards. Nodes start ticked unless they are bypassed in Flame.

function shortPath(p) {
    const parts = String(p || '').split('/').filter(Boolean);
    return parts.length > 3 ? '\u2026/' + parts.slice(-3).join('/') : String(p || '');
}

async function toggleRenderPicker(item) {
    const picker = item.nextElementSibling, disc = item.querySelector('.disc');
    if (!picker.hidden) { picker.hidden = true; disc.classList.remove('open'); return; }
    picker.hidden = false;
    disc.classList.add('open');
    await loadRenderPicker(item.dataset.batch, picker);
}

// Nodes are grouped by render folder, which is their schematic colour label in
// Flame. Tick nodes to render them, or to move them into a folder; each folder
// can also be rendered on its own.
// Folded render folders, remembered in this browser: "batch group\nfolder"
const RFOLDED_KEY = 'firestormRenderFoldersFolded';
let rFolded = new Set();
try { rFolded = new Set(JSON.parse(localStorage.getItem(RFOLDED_KEY) || '[]')); } catch {}
function saveRFolded() {
    try { localStorage.setItem(RFOLDED_KEY, JSON.stringify([...rFolded])); } catch {}
}

// The folder menu: labels already used in this batch, then Flame's preset colour
// labels (colour_coding.cfg). A new label is made in Flame or in that file. An
// older bridge sends no labels, so the folders shown in the list are offered instead.
function labelOptions(labels, folderNames) {
    if (!labels.length) labels = folderNames.filter(Boolean).map(n => ({name: n, source: 'batch'}));
    const group = (title, list) => list.length
        ? '<optgroup label="'+esc(title)+'">' + list.map(l => '<option value="'+esc(l.name)+'">'+esc(l.name)+'</option>').join('') + '</optgroup>'
        : '';
    return '<option value="">Choose a folder\u2026</option>' +
        group('In this batch', labels.filter(l => l.source === 'batch')) +
        group('Flame colour labels', labels.filter(l => l.source === 'preset'));
}

function folderColour(c) {
    if (!c || c.every(v => v === 0)) return 'transparent';
    return 'rgb(' + c.map(v => Math.round(Math.min(1, Math.max(0, v)) * 255)).join(',') + ')';
}

async function loadRenderPicker(name, picker, keepTicked) {
    picker.innerHTML = '<div class="empty">Loading nodes...</div>';
    let data;
    try {
        data = await api('get_batch_render_nodes', {name});
    } catch (e) {
        picker.innerHTML = '<div class="empty">' + (/Unknown action/.test(e.message)
            ? 'Flame is running an older bridge. Restart Flame to choose nodes.'
            : 'Error: ' + esc(e.message)) + '</div>';
        return;
    }
    if (!data.nodes.length) { picker.innerHTML = '<div class="empty">No Render or Write File nodes</div>'; return; }
    const nodes = data.nodes;
    const ticked = id => keepTicked ? keepTicked.has(id) : !nodes.find(n => n.id === id).bypass;

    const folders = new Map();
    nodes.forEach(n => {
        if (!folders.has(n.folder || '')) folders.set(n.folder || '', []);
        folders.get(n.folder || '').push(n);
    });
    const names = [...folders.keys()].filter(Boolean).sort((x, y) => x.localeCompare(y));
    if (folders.has('')) names.push('');

    // One line per node: type and name. The path or destination, shot, frame range
    // and schematic position are in the row's tooltip.
    const row = n => {
        const where = n.type === 'Write File' ? n.path : (n.destination || '');
        const tip = [where, n.shot_name ? 'shot ' + n.shot_name : '', 'frames ' + n.range_start + '\u2013' + n.range_end,
                     'at ' + n.pos[0] + ', ' + n.pos[1]].filter(Boolean).join('\n');
        return '<label class="rnode" title="'+esc(tip)+'">' +
            '<input type="checkbox" class="rnode-cb" value="'+esc(n.id)+'"'+(ticked(n.id) ? ' checked' : '')+'>' +
            '<span class="rnode-head"><span class="rnode-type">'+esc(n.type)+'</span> '+esc(n.name || '(unnamed)') +
                (n.bypass ? ' <span class="rnode-bypass">bypassed in Flame</span>' : '') + '</span>' +
        '</label>';
    };
    picker.innerHTML =
    '<div class="rnode-top"><button class="btn sm rnode-all" title="Tick or untick every node"></button></div>' +
    names.map(f => {
        const list = folders.get(f);
        const folded = rFolded.has(name + '\n' + f);
        return '<div class="rfolder'+(folded ? ' folded' : '')+'" data-folder="'+esc(f)+'">' +
            '<div class="rfolder-head">' +
                '<span class="disc rfolder-fold'+(folded ? '' : ' open')+'" title="Fold or unfold this folder">&#9654;</span>' +
                '<input type="checkbox" class="rfolder-all" title="Tick or untick every node in this folder">' +
                (f ? '<span class="swatch" style="background:'+folderColour(list[0].colour)+'"></span>' : '') +
                '<span class="rfolder-name rfolder-fold" title="Fold or unfold this folder">'+(f ? esc(f) : 'No folder')+'</span>' +
                '<span class="tree-count">'+list.length+'</span>' +
                (f ? '<button class="btn sm rfolder-render" title="Render every node in this folder">Render folder</button>' : '') +
            '</div>' +
            list.map(row).join('') +
        '</div>';
    }).join('') +
    '<div class="rnode-controls">' +
        '<select class="rnode-option">' + data.render_options.map(o => '<option>'+esc(o)+'</option>').join('') + '</select>' +
        '<button class="btn primary rnode-go"></button>' +
    '</div>' +
    '<div class="rnode-controls">' +
        '<select class="rnode-folder-pick" title="Folder: a colour label from Flame">' + labelOptions(data.labels || [], names) + '</select>' +
        '<button class="btn rnode-move" title="Put the ticked nodes in this folder">Move ticked</button>' +
        '<button class="btn rnode-unfile" title="Take the ticked nodes out of their folders">Unfile</button>' +
    '</div>' +

    '<div class="rnode-status"></div>';

    const boxes = () => [...picker.querySelectorAll('.rnode-cb')];
    const tickedIds = () => boxes().filter(cb => cb.checked).map(cb => cb.value);
    const status = picker.querySelector('.rnode-status');
    const update = () => {
        const count = tickedIds().length;
        const go = picker.querySelector('.rnode-go');
        go.textContent = count ? 'Render ' + count + ' ticked' : 'Nothing ticked';
        go.disabled = !count;
        picker.querySelector('.rnode-all').textContent = count === boxes().length ? 'Deselect all' : 'Select all';
        picker.querySelector('.rnode-move').disabled = !count;
        picker.querySelector('.rnode-unfile').disabled = !count;
        picker.querySelectorAll('.rfolder').forEach(fd => {
            const cbs = [...fd.querySelectorAll('.rnode-cb')], on = cbs.filter(cb => cb.checked).length;
            const all = fd.querySelector('.rfolder-all');
            all.checked = on === cbs.length;
            all.indeterminate = on > 0 && on < cbs.length;
        });
    };
    boxes().forEach(cb => cb.addEventListener('change', update));
    picker.querySelectorAll('.rfolder-all').forEach(all => all.addEventListener('change', () => {
        all.closest('.rfolder').querySelectorAll('.rnode-cb').forEach(cb => { cb.checked = all.checked; });
        update();
    }));
    picker.querySelectorAll('.rfolder-fold').forEach(el => el.addEventListener('click', () => {
        const fd = el.closest('.rfolder'), key = name + '\n' + fd.dataset.folder;
        const folded = fd.classList.toggle('folded');
        fd.querySelector('.disc').classList.toggle('open', !folded);
        if (folded) rFolded.add(key); else rFolded.delete(key);
        saveRFolded();
    }));
    picker.querySelectorAll('.rfolder-render').forEach(btn => btn.addEventListener('click', () => {
        const fd = btn.closest('.rfolder');
        renderPicked(name, picker, nodes, [...fd.querySelectorAll('.rnode-cb')].map(cb => cb.value),
                     'folder "' + fd.dataset.folder + '"');
    }));
    picker.querySelector('.rnode-go').addEventListener('click', () => renderPicked(name, picker, nodes, tickedIds(), ''));
    const fileTicked = async folder => {
        const ids = tickedIds();
        try {
            const r = await api('set_batch_node_folder', {name, nodes: ids, folder});
            await loadRenderPicker(name, picker, new Set(ids));
            const st = picker.querySelector('.rnode-status');
            const bad = r.problems && r.problems.length;
            st.textContent = bad ? 'Not fully done: ' + r.problems.join('; ')
                : (folder ? 'Moved ' + ids.length + ' to "' + folder + '".' : 'Took ' + ids.length + ' out of their folders.');
            st.classList.toggle('warn', !!bad);
        } catch (e) {
            status.textContent = 'Not changed: ' + e.message;
        }
    };
    picker.querySelector('.rnode-all').addEventListener('click', () => {
        const on = tickedIds().length !== boxes().length;
        boxes().forEach(cb => { cb.checked = on; });
        update();
    });
    const pick = picker.querySelector('.rnode-folder-pick');
    picker.querySelector('.rnode-move').addEventListener('click', () => {
        if (!pick.value) { status.textContent = 'Choose a folder first.'; return; }
        fileTicked(pick.value);
    });
    picker.querySelector('.rnode-unfile').addEventListener('click', () => fileTicked(''));
    update();
}

async function renderPicked(name, picker, nodes, ids, what) {
    if (!ids.length) return;
    const option = picker.querySelector('.rnode-option').value;
    const describe = id => {
        const n = nodes.find(x => x.id === id);
        return '  ' + n.type + ' ' + (n.name || '(unnamed)') + '  ' + (n.type === 'Write File' ? shortPath(n.path) : n.destination);
    };
    const skipped = nodes.length - ids.length;
    if (!confirm('Render ' + (what ? what + ': ' : '') + ids.length + ' of ' + nodes.length + ' nodes in "' + name + '" (' + option + ')?\n\n' +
                 ids.map(describe).join('\n') +
                 (skipped ? '\n\nThe other ' + skipped + ' are bypassed for this render and restored afterwards.' : '') +
                 (option === 'Foreground' ? '\n\nFlame and this dashboard are busy until the render finishes.' : ''))) return;
    const status = picker.querySelector('.rnode-status');
    try {
        await api('render_batch_nodes', {name, nodes: ids, render_option: option});
        status.textContent = 'Render started. The Action Log shows when it finishes; Bypass is then restored.';
    } catch (e) {
        status.textContent = 'Not rendered: ' + e.message;
    }
}

document.getElementById('batch-body').addEventListener('click', e => {
    const t = e.target.closest('.batch-toggle');
    if (t) toggleRenderPicker(t.closest('.batch-item'));
});

// ===========================================================================
// Desktop Browser (right pane, top)
// ===========================================================================
async function refreshDesktop() {
    try {
        const [batchGroups, reelGroups] = await Promise.all([
            api('get_batch_groups'),
            api('get_desktop_reel_groups'),
        ]);
        const body = document.getElementById('desktop-body');
        let html = '';
        if (batchGroups.length) {
            html += '<div class="tree-section-label">Batch Groups</div>';
            batchGroups.forEach(bg => {
                html += '<div class="tree-item">' +
                    '<span class="tree-icon">&#9881;</span>' +
                    '<span class="tree-label">'+esc(bg.name)+'</span>' +
                    '<div class="batch-btns">' +
                        '<button class="btn" onclick="openBatch(\''+esc(bg.name)+'\')" style="padding:1px 6px;font-size:10px;">Open</button>' +
                        '<button class="btn" onclick="renderBatch(\''+esc(bg.name)+'\')" style="padding:1px 6px;font-size:10px;">Render All</button>' +
                    '</div>' +
                '</div>';
            });
        }
        if (reelGroups.length) {
            html += '<div class="tree-section-label" style="margin-top:4px;">Reel Groups</div>';
            reelGroups.forEach(rg => {
                html += '<div class="tree-item" onclick="toggleReelGroup(this, \''+esc(rg.name)+'\')">' +
                    '<span class="tree-icon">&#9654;</span>' +
                    '<span class="tree-label">'+esc(rg.name)+'</span>' +
                '</div>' +
                '<div class="tree-children" id="rg-'+esc(rg.name)+'" style="display:none;"></div>';
            });
        }
        if (!html) html = '<div class="empty">Desktop is empty</div>';
        body.innerHTML = html;
    } catch (e) {
        document.getElementById('desktop-body').innerHTML = '<div class="empty">Error: '+esc(e.message)+'</div>';
    }
}

async function toggleReelGroup(el, name) {
    const childDiv = document.getElementById('rg-' + name);
    if (!childDiv) return;
    if (childDiv.style.display !== 'none') {
        childDiv.style.display = 'none';
        el.querySelector('.tree-icon').innerHTML = '&#9654;';
        return;
    }
    el.querySelector('.tree-icon').innerHTML = '&#9660;';
    childDiv.style.display = 'block';
    childDiv.innerHTML = '<div class="empty" style="padding:4px 8px;">Loading...</div>';
    try {
        const data = await api('get_reel_group_contents', {name});
        if (!data.reels || !data.reels.length) {
            childDiv.innerHTML = '<div class="empty" style="padding:4px 8px;">Empty</div>';
            return;
        }
        // Sequences and clips carry their Wiretap node (a bridge from before thumbnails
        // sends neither node nor sequences, and the rows keep their icons)
        const entry = (c, icon, label) =>
            '<div class="tree-item" style="padding-left:16px;"' +
                (c.node ? ' data-kind="desktop-frame" data-name="'+esc(c.name)+'" data-node="'+esc(c.node)+'"' : '') + '>' +
                thumbCell(c.node, icon) +
                '<span class="tree-label">'+esc(c.name)+'</span>' +
                (label ? '<span class="tree-count">'+label+'</span>' : '') +
            '</div>';
        childDiv.innerHTML = data.reels.map(r => {
            const seqs = r.sequences || [];
            const count = r.clips.length + seqs.length;
            return '<div class="tree-item" onclick="toggleDesktopReel(this, \''+esc(name)+'\', \''+esc(r.name)+'\')">' +
                '<span class="tree-icon">&#127902;</span>' +
                '<span class="tree-label">'+esc(r.name)+'</span>' +
                '<span class="tree-count">'+count+(count === 1 ? ' item' : ' items')+'</span>' +
            '</div>' +
            '<div class="tree-children" id="dr-'+esc(name)+'-'+esc(r.name)+'" style="display:none;">' +
                seqs.map(c => entry(c, '&#127916;', 'sequence')).join('') +
                r.clips.map(c => entry(c, '&#127910;', '')).join('') +
            '</div>';
        }).join('');
        observeThumbs();
    } catch (e) {
        childDiv.innerHTML = '<div class="empty" style="padding:4px 8px;">Error: '+esc(e.message)+'</div>';
    }
}

function toggleDesktopReel(el, rgName, reelName) {
    event.stopPropagation();
    const childDiv = document.getElementById('dr-' + rgName + '-' + reelName);
    if (!childDiv) return;
    childDiv.style.display = childDiv.style.display === 'none' ? 'block' : 'none';
}

// Right-click a Desktop clip or sequence for the frame viewer
document.getElementById('desktop-body').addEventListener('contextmenu', e => {
    const row = e.target.closest('.tree-item[data-kind="desktop-frame"]');
    if (row) showFrameMenu(e, row.dataset.name, row.dataset.node);
});

// ===========================================================================
// Library browser: a tree, like a Finder list view
// ===========================================================================
// Every container (library, folder, reel group, reel) unfolds in place. Its
// contents come from browse_library when it is first opened and are kept until
// Refresh. Which ones are open is remembered in this browser between visits.
// Clicking a container also selects it: + Folder creates the folder there.
// Option-click unfolds everything below.

const TREE_KEY = 'firestormLibTreeOpen';
const treeCache = new Map();          // key -> browse_library reply
let treeOpen = new Set();
try { treeOpen = new Set(JSON.parse(localStorage.getItem(TREE_KEY) || '[]')); } catch {}
let treeSelected = null;              // {lib, path, fpath} of the selected container

function saveTreeOpen() {
    try { localStorage.setItem(TREE_KEY, JSON.stringify([...treeOpen])); } catch {}
}

// A container's key: library name and the slash path below it
function treeKey(lib, path) { return lib + '\n' + path; }

// [key in the bridge's reply, kind, icon, label]
const CONTAINER_ROWS = [
    ['folders', 'folder', '&#128193;', ''],
    ['reel_groups', 'reel_group', '&#128450;', 'reel group'],
    ['reels', 'reel', '&#127902;', ''],
];

async function refreshLibrary() {
    const body = document.getElementById('library-body');
    try {
        libraries = await api('get_libraries');
    } catch (e) {
        body.innerHTML = '<div class="empty">Error: '+esc(e.message)+'</div>';
        return;
    }
    treeCache.clear();
    if (!libraries.length) { body.innerHTML = '<div class="empty">No libraries</div>'; return; }
    body.innerHTML = libraries.map(lib =>
        containerNode({lib: lib.name, path: '', fpath: '', kind: 'library', name: lib.name,
                       icon: '&#128218;', label: '', depth: 0})).join('');
    reopenTree(body);
}

// One container row plus the (hidden until opened) box for its contents
function containerNode(n) {
    const key = treeKey(n.lib, n.path);
    const sel = treeSelected && treeKey(treeSelected.lib, treeSelected.path) === key;
    return '<div class="tnode">' +
        '<div class="tree-item'+(sel ? ' selected' : '')+'" data-kind="container"' +
            ' data-lib="'+esc(n.lib)+'" data-path="'+esc(n.path)+'" data-fpath="'+esc(n.fpath)+'"' +
            ' style="padding-left:'+(8 + n.depth * 16)+'px">' +
            '<span class="disc">&#9654;</span>' +
            '<span class="tree-icon">'+n.icon+'</span>' +
            '<span class="tree-label">'+esc(n.name)+'</span>' +
            (n.label ? '<span class="tree-count">'+n.label+'</span>' : '') +
        '</div>' +
        '<div class="tnode-children" data-depth="'+(n.depth + 1)+'" hidden></div>' +
    '</div>';
}

function leafRow(depth, inner, attrs) {
    return '<div class="tree-item"'+(attrs || '')+' style="padding-left:'+(8 + depth * 16 + 14)+'px">'+inner+'</div>';
}

function renderChildren(row, contents) {
    const lib = row.dataset.lib, path = row.dataset.path, fpath = row.dataset.fpath;
    const box = row.nextElementSibling, depth = +box.dataset.depth;
    // Clip actions take the container's full path, as a reel or a folder
    const cType = (contents.type === 'PyReel') ? 'reel' : 'folder';
    let html = '';
    CONTAINER_ROWS.forEach(([key, kind, icon, label]) => {
        (contents[key] || []).forEach(c => {
            html += containerNode({lib, path: path ? path + '/' + c.name : c.name,
                fpath: kind === 'folder' ? (fpath ? fpath + '/' + c.name : c.name) : fpath,
                kind, name: c.name, icon, label, depth});
        });
    });
    (contents.sequences || []).forEach(sq => {
        html += leafRow(depth,
            thumbCell(sq.node, '&#127916;') +
            '<span class="tree-label">'+esc(sq.name)+'</span>' +
            '<span class="tree-count">sequence</span>',
            ' data-kind="sequence" data-name="'+esc(sq.name)+'" data-node="'+esc(sq.node || '')+'"');
    });
    (contents.batch_groups || []).forEach(bg => {
        html += leafRow(depth,
            '<span class="tree-icon">&#9881;</span>' +
            '<span class="tree-label">'+esc(bg.name)+'</span>' +
            '<span class="tree-count">batch group</span>');
    });
    (contents.clips || []).forEach(c => {
        const sel = selectedClip && selectedClip.lib === lib && selectedClip.path === path && selectedClip.name === c.name;
        html += leafRow(depth,
            thumbCell(c.node, '&#127910;') +
            '<span class="tree-label">'+esc(c.name)+'</span>',
            ' data-kind="clip" data-lib="'+esc(lib)+'" data-path="'+esc(path)+'" data-ctype="'+cType+'"' +
            ' data-name="'+esc(c.name)+'" data-node="'+esc(c.node || '')+'"' + (sel ? ' data-sel="1"' : ''));
    });
    if (!html) html = '<div class="empty tree-empty" style="padding-left:'+(8 + depth * 16 + 14)+'px">Empty</div>';
    box.innerHTML = html;
    box.querySelectorAll('[data-sel]').forEach(el => el.classList.add('selected'));
    observeThumbs();
}

async function loadNode(row) {
    const key = treeKey(row.dataset.lib, row.dataset.path);
    if (!treeCache.has(key))
        treeCache.set(key, await api('browse_library', {library: row.dataset.lib, path: row.dataset.path}));
    renderChildren(row, treeCache.get(key));
}

async function openNode(row, deep) {
    const box = row.nextElementSibling;
    row.querySelector('.disc').classList.add('open');
    box.hidden = false;
    treeOpen.add(treeKey(row.dataset.lib, row.dataset.path));
    saveTreeOpen();
    if (!box.childElementCount || box.dataset.stale) {
        box.innerHTML = '<div class="empty tree-empty">Loading...</div>';
        delete box.dataset.stale;
        try {
            await loadNode(row);
        } catch (e) {
            // These pages are read from disk on every load, but Flame keeps the bridge it started with
            const stale = /Unknown action/.test(e.message);
            box.innerHTML = '<div class="empty tree-empty">' + (stale
                ? 'This dashboard is newer than the bridge Flame is running. Restart Flame to browse libraries.'
                : 'Error: ' + esc(e.message)) + '</div>';
            return;
        }
    }
    const inner = [...box.querySelectorAll(':scope > .tnode > .tree-item')];
    if (deep) {
        for (const child of inner) await openNode(child, true);
    } else {
        reopenTree(box);
    }
}

function closeNode(row) {
    row.querySelector('.disc').classList.remove('open');
    row.nextElementSibling.hidden = true;
    treeOpen.delete(treeKey(row.dataset.lib, row.dataset.path));
    saveTreeOpen();
}

// Open whatever was open before, below `root`
function reopenTree(root) {
    root.querySelectorAll(':scope > .tnode > .tree-item').forEach(row => {
        if (treeOpen.has(treeKey(row.dataset.lib, row.dataset.path))) openNode(row, false);
    });
}

// After a change in Flame: drop the cached contents and reload what is open
function reloadLibraryTree() {
    treeCache.clear();
    const body = document.getElementById('library-body');
    body.querySelectorAll('.tnode-children').forEach(box => { box.dataset.stale = '1'; });
    body.querySelectorAll(':scope > .tnode > .tree-item').forEach(row => {
        if (!row.nextElementSibling.hidden) openNode(row, false);
    });
}

function selectContainer(row) {
    document.querySelectorAll('#library-body .tree-item.selected').forEach(i => i.classList.remove('selected'));
    row.classList.add('selected');
    treeSelected = {lib: row.dataset.lib, path: row.dataset.path, fpath: row.dataset.fpath};
    currentLibrary = row.dataset.lib;
}

function selectClip(row) {
    document.querySelectorAll('#library-body .tree-item.selected').forEach(i => i.classList.remove('selected'));
    row.classList.add('selected');
    selectedClip = {lib: row.dataset.lib, path: row.dataset.path, name: row.dataset.name};
}

// Folders only: where + Folder creates a new folder
function getCurrentFolderPath(appendName) {
    let parts = treeSelected && treeSelected.fpath ? treeSelected.fpath.split('/') : [];
    if (appendName) parts.push(appendName);
    return parts.join('/');
}

(function () {
    const body = document.getElementById('library-body');
    body.addEventListener('click', e => {
        const row = e.target.closest('.tree-item');
        if (!row) return;
        if (row.dataset.kind === 'container') {
            selectContainer(row);
            if (row.nextElementSibling.hidden || e.altKey) openNode(row, e.altKey);
            else closeNode(row);
        } else if (row.dataset.kind === 'clip') {
            selectClip(row);
        }
    });
    body.addEventListener('contextmenu', e => {
        const row = e.target.closest('.tree-item');
        if (!row) return;
        if (row.dataset.kind === 'clip')
            showCtxMenu(e, row.dataset.name, row.dataset.path, row.dataset.ctype, row.dataset.lib, row.dataset.node);
        else if (row.dataset.kind === 'sequence' && row.dataset.node)
            showFrameMenu(e, row.dataset.name, row.dataset.node);
    });
})();

// ===========================================================================
// Thumbnails and the frame viewer
// ===========================================================================
// The bridge reads frames from the framestore one at a time (about 2 s each the
// first time, then cached), so thumbnails load as rows scroll into view, two
// requests at a time.
let thumbsUnsupported = false;   // the running bridge predates /thumb
let thumbObserver = null;
const thumbQueue = [];
let thumbActive = 0;

function thumbCell(node, icon) {
    if (!node) return '<span class="tree-icon">'+icon+'</span>';
    return '<span class="thumb" data-node="'+esc(node)+'">'+icon+'</span>';
}

async function fetchFrame(node, width, frame) {
    const q = new URLSearchParams({node, w: width});
    if (frame != null) q.set('frame', frame);
    const r = await fetch('/thumb?' + q, {headers: authHeaders()});
    checkAuth(r);
    if (r.status === 404) {
        thumbsUnsupported = true;
        throw new Error('Flame is running an older bridge. Restart Flame to see frames.');
    }
    if (!r.ok) {
        let msg = 'HTTP ' + r.status;
        try { msg = (await r.json()).error || msg; } catch {}
        throw new Error(msg);
    }
    let info = {};
    try { info = JSON.parse(r.headers.get('X-Frame-Info') || '{}'); } catch {}
    return {url: URL.createObjectURL(await r.blob()), info};
}

function observeThumbs() {
    // Called again whenever a branch opens, in either browser: rows already queued
    // or loaded are left alone. The viewport is the root; a scrolled-away panel
    // clips its rows, so they still wait until they are seen.
    if (thumbObserver) thumbObserver.disconnect();
    if (thumbsUnsupported) return;
    thumbObserver = new IntersectionObserver(entries => entries.forEach(en => {
        if (!en.isIntersecting) return;
        thumbObserver.unobserve(en.target);
        en.target.dataset.queued = '1';
        thumbQueue.push(en.target);
        pumpThumbs();
    }), {rootMargin: '200px'});
    document.querySelectorAll('.thumb[data-node]:not([data-queued])').forEach(el => thumbObserver.observe(el));
}

function pumpThumbs() {
    while (thumbActive < 2 && thumbQueue.length) {
        const el = thumbQueue.shift();
        if (!el.isConnected || thumbsUnsupported) continue;   // browsed away, or no support
        thumbActive++;
        loadThumb(el).finally(() => { thumbActive--; pumpThumbs(); });
    }
}

async function loadThumb(el) {
    el.classList.add('loading');
    try {
        const {url, info} = await fetchFrame(el.dataset.node, 128);
        if (info.blank) {
            URL.revokeObjectURL(url);
            el.innerHTML = '<span class="thumb-note">black</span>';
            el.title = 'Every pixel is black: effects not rendered, or a black frame';
        } else {
            const img = new Image();
            img.onload = () => URL.revokeObjectURL(url);
            img.src = url;
            el.innerHTML = '';
            el.appendChild(img);
            el.title = 'Frame ' + info.frame + ' of ' + info.frames + ' (0-based)';
        }
    } catch (e) {
        el.title = 'No thumbnail: ' + e.message;
    } finally {
        el.classList.remove('loading');
    }
}

let frameView = null;   // {name, node, frames}

function openFrameView(name, node) {
    frameView = {name, node, frames: 0};
    document.getElementById('frame-title').textContent = name;
    document.getElementById('frame-slider').style.display = 'none';
    document.getElementById('frame-caption').textContent = '';
    document.getElementById('frame-modal').classList.add('show');
    loadFrameView(null);
}

async function loadFrameView(frame) {
    const view = frameView;
    const img = document.getElementById('frame-img'), msg = document.getElementById('frame-msg');
    msg.textContent = 'Reading frame...';
    msg.style.display = '';
    img.style.opacity = '0.4';
    try {
        const {url, info} = await fetchFrame(view.node, 960, frame);
        if (view !== frameView) { URL.revokeObjectURL(url); return; }   // closed or switched meanwhile
        if (img.src.startsWith('blob:')) URL.revokeObjectURL(img.src);
        img.src = url;
        img.style.display = 'block';
        img.style.opacity = '1';
        msg.style.display = 'none';
        const slider = document.getElementById('frame-slider');
        slider.max = Math.max(0, info.frames - 1);
        slider.value = info.frame;
        slider.style.display = info.frames > 1 ? '' : 'none';
        document.getElementById('frame-caption').textContent =
            'Frame ' + info.frame + ' of ' + info.frames + ' (0-based) \u00b7 ' +
            info.source_width + '\u00d7' + info.source_height +
            (info.blank ? ' \u00b7 every pixel black: effects not rendered, or a black frame' : '');
    } catch (e) {
        if (view !== frameView) return;
        img.style.display = 'none';
        msg.textContent = 'Could not read the frame: ' + e.message;
    }
}

// Right-click menu for rows with frames but no clip actions (sequences)
function showFrameMenu(e, name, node) {
    e.preventDefault();
    e.stopPropagation();
    const menu = document.getElementById('context-menu');
    menu.innerHTML = '<div class="ctx-item" onclick="openFrameView(\''+esc(name)+'\', \''+esc(node)+'\')">&#128444; View Frames</div>';
    placeMenu(menu, e);
}


// ===========================================================================
// Context menu
// ===========================================================================
function showCtxMenu(e, clipName, containerName, containerType, libraryName, node = '') {
    e.preventDefault();
    e.stopPropagation();
    contextMenuData = {clipName, containerName, containerType, libraryName, node};
    const menu = document.getElementById('context-menu');
    menu.innerHTML =
        (node && !thumbsUnsupported ? '<div class="ctx-item" onclick="openFrameView(contextMenuData.clipName, contextMenuData.node)">&#128444; View Frames</div>' : '') +
        '<div class="ctx-item" onclick="ctxGetInfo()">&#9432; Get Info / Metadata</div>' +
        '<div class="ctx-item" onclick="ctxCopyName()">&#128203; Copy Clip Name</div>' +
        '<div class="ctx-item" onclick="ctxCopyPath()">&#128203; Copy File Path</div>' +
        '<div class="ctx-item" onclick="ctxRevealFinder()">&#128194; Reveal in Finder</div>' +
        '<div class="ctx-sep"></div>' +
        '<div class="ctx-item" onclick="ctxRename()">&#9998; Rename</div>' +
        '<div class="ctx-sep"></div>' +
        '<div class="ctx-item danger" onclick="ctxDelete()">&#128465; Delete</div>';
    placeMenu(menu, e);
}

function placeMenu(menu, e) {
    menu.style.display = 'block';
    const mr = menu.getBoundingClientRect();
    let x = e.clientX, y = e.clientY;
    if (x + mr.width > window.innerWidth) x = window.innerWidth - mr.width - 4;
    if (y + mr.height > window.innerHeight) y = window.innerHeight - mr.height - 4;
    menu.style.left = x + 'px';
    menu.style.top = y + 'px';
}

document.addEventListener('click', () => {
    document.getElementById('context-menu').style.display = 'none';
});

async function ctxGetInfo() {
    const d = contextMenuData;
    try {
        const info = await api('get_clip_info', {
            library: d.libraryName,
            [d.containerType]: d.containerName,
            clip: d.clipName
        });
        document.getElementById('clip-info-title').textContent = d.clipName;
        document.getElementById('clip-info-body').innerHTML = Object.entries(info).map(([k,v]) =>
            '<div class="kv"><span class="kv-key">'+k+'</span><span class="kv-val">'+esc(String(v))+'</span></div>'
        ).join('');
        document.getElementById('clip-info-modal').classList.add('show');
    } catch (e) { alert('Error getting clip info: ' + e.message); }
}

function ctxCopyName() {
    navigator.clipboard.writeText(contextMenuData.clipName);
}

async function ctxCopyPath() {
    const d = contextMenuData;
    try {
        const r = await api('get_clip_file_path', {library: d.libraryName, container: d.containerName, clip: d.clipName, container_type: d.containerType});
        if (r.file_path) navigator.clipboard.writeText(r.file_path);
        else alert('No file path available for this clip.');
    } catch (e) { alert('Error: ' + e.message); }
}

async function ctxRevealFinder() {
    const d = contextMenuData;
    try {
        const r = await api('get_clip_file_path', {library: d.libraryName, container: d.containerName, clip: d.clipName, container_type: d.containerType});
        if (!r.file_path) { alert('No file path available.'); return; }
        await api('reveal_in_finder', {path: r.file_path});
    } catch (e) { alert('Error: ' + e.message); }
}

function ctxRename() {
    const d = contextMenuData;
    document.getElementById('rename-input').value = d.clipName;
    document.getElementById('rename-data').value = JSON.stringify(d);
    document.getElementById('rename-modal').classList.add('show');
    const inp = document.getElementById('rename-input');
    inp.focus(); inp.select();
}

async function doRenameClip() {
    const d = JSON.parse(document.getElementById('rename-data').value);
    const newName = document.getElementById('rename-input').value.trim();
    if (!newName) return alert('Name required');
    closeModal('rename-modal');
    try {
        await api('rename_clip', {library: d.libraryName, container: d.containerName, clip: d.clipName, new_name: newName, container_type: d.containerType});
        reloadLibraryTree();
    } catch (e) { alert('Error: ' + e.message); }
}

async function ctxDelete() {
    const d = contextMenuData;
    if (!confirm('Delete clip "' + d.clipName + '"? This cannot be undone.')) return;
    try {
        await api('delete_clip', {library: d.libraryName, container: d.containerName, clip: d.clipName, container_type: d.containerType});
        reloadLibraryTree();
    } catch (e) { alert('Error: ' + e.message); }
}

// ===========================================================================
// Action log
// ===========================================================================
let lastLogLength = 0;

async function refreshLog() {
    try {
        const r = await fetch('/log', {headers: authHeaders()});
        checkAuth(r);
        const d = await r.json();
        if (!d.ok) return;
        const entries = d.log;
        if (entries.length === lastLogLength) return;
        lastLogLength = entries.length;
        const body = document.getElementById('log-body');
        if (!entries.length) { body.innerHTML = '<div class="empty">No actions yet</div>'; return; }
        body.innerHTML = entries.slice().reverse().map(e =>
            '<div class="log-entry">' +
                '<span class="log-time">'+e.time+'</span>' +
                '<span class="log-action">'+e.action+'</span>' +
                '<span class="log-status '+(e.status==='ok'?'ok':'error')+'">'+(e.status==='ok'?'OK':'ERR')+'</span>' +
                '<span class="log-ms">'+e.ms+'ms</span>' +
                (e.client ? '<span class="log-ms">'+esc(e.client)+'</span>' : '') +
                (e.agent ? '<span class="log-ms">'+esc(e.agent)+'</span>' : '') +
                (e.error ? '<span class="log-error">'+esc(e.error)+'</span>' : '') +
            '</div>'
        ).join('');
    } catch {}
}

function clearLog() {
    lastLogLength = 0;
    document.getElementById('log-body').innerHTML = '<div class="empty">No actions yet</div>';
}

// ===========================================================================
// Toolbar actions
// ===========================================================================
function showImportModal() {
    document.getElementById('import-modal').classList.add('show');
    document.getElementById('file-browser').style.display = 'none';
    populateImportDests();
    document.getElementById('import-path').focus();
}

async function doImport() {
    const path = document.getElementById('import-path').value.trim();
    const dest = document.getElementById('import-dest-select').value;
    if (!path) return alert('Path is required');
    closeModal('import-modal');
    try {
        const result = await api('import_clip', {path, destination: dest || undefined});
        alert('Imported: ' + result.join(', '));
        refreshLibrary();
    } catch (e) { alert('Import error: ' + e.message); }
}

async function populateImportDests() {
    const sel = document.getElementById('import-dest-select');
    sel.innerHTML = '<option value="">Default (first reel)</option>';
    try {
        for (const lib of libraries) {
            const contents = await api('get_library_contents', {library: lib.name});
            if (contents.folders) contents.folders.forEach(f => {
                const opt = document.createElement('option');
                opt.value = f.name;
                opt.textContent = lib.name + ' / ' + f.name + ' (folder)';
                sel.appendChild(opt);
            });
            if (contents.reels) contents.reels.forEach(r => {
                const opt = document.createElement('option');
                opt.value = r.name;
                opt.textContent = lib.name + ' / ' + r.name + ' (reel)';
                sel.appendChild(opt);
            });
        }
    } catch {}
}

function showNewFolderFromImport() {
    showCreateFolderModal();
}

async function commitProject() {
    try { await api('commit_project'); } catch (e) { alert('Commit error: ' + e.message); }
}

async function sendConsoleMsg() {
    const input = document.getElementById('console-input');
    const msg = input.value.trim();
    if (!msg) return;
    try {
        await api('show_console_message', {message: msg, type: 'info', duration: 5});
        input.value = '';
    } catch (e) { alert('Error: ' + e.message); }
}

// ===========================================================================
// File browser (import modal)
// ===========================================================================
let fbCurrentPath = '/';

function toggleFileBrowser() {
    const fb = document.getElementById('file-browser');
    if (fb.style.display === 'none') {
        fb.style.display = 'flex';
        const cur = document.getElementById('import-path').value.trim();
        fbGo(cur || '/Volumes');
    } else {
        fb.style.display = 'none';
    }
}

async function fbGo(path) {
    if (!path) path = '/';
    try {
        const result = await api('list_directory', {path});
        fbCurrentPath = result.path;
        document.getElementById('fb-path').value = result.path;
        const list = document.getElementById('fb-list');
        if (!result.entries.length) { list.innerHTML = '<div class="empty">Empty directory</div>'; return; }
        list.innerHTML = result.entries.map(e =>
            '<div class="fb-item" ' +
                'ondblclick="' + (e.is_dir ? "fbGo('" + esc(e.path) + "')" : "fbSelect('" + esc(e.path) + "')") + '" ' +
                'onclick="fbSelect(\''+esc(e.path)+'\')" ' +
                'data-path="'+esc(e.path)+'">' +
                '<span class="tree-icon">'+(e.is_dir ? '&#128193;' : '&#128196;')+'</span>' +
                '<span class="tree-label">'+esc(e.name)+'</span>' +
                (!e.is_dir && e.size ? '<span class="fb-size">'+fmtSize(e.size)+'</span>' : '') +
            '</div>'
        ).join('');
    } catch (e) {
        document.getElementById('fb-list').innerHTML = '<div class="empty">Error: '+esc(e.message)+'</div>';
    }
}

function fbUp() {
    const parts = fbCurrentPath.split('/').filter(Boolean);
    parts.pop();
    fbGo('/' + parts.join('/'));
}

function fbSelect(path) {
    document.getElementById('import-path').value = path;
    document.querySelectorAll('.fb-item').forEach(el =>
        el.classList.toggle('selected', el.dataset.path === path));
}

function fmtSize(bytes) {
    if (!bytes) return '';
    const u = ['B','KB','MB','GB'];
    const i = Math.floor(Math.log(bytes) / Math.log(1024));
    return (bytes / Math.pow(1024, i)).toFixed(i > 0 ? 1 : 0) + ' ' + u[i];
}

// ===========================================================================
// Create folder/reel modals
// ===========================================================================
function showCreateFolderModal() {
    const hint = document.getElementById('folder-location-hint');
    if (!currentLibrary) {
        populateLibrarySelect('folder-library');
        document.getElementById('folder-library-row').style.display = '';
        hint.style.display = 'none';
    } else {
        document.getElementById('folder-library-row').style.display = 'none';
        const folderPath = getCurrentFolderPath();
        const loc = folderPath ? currentLibrary + ' / ' + folderPath : currentLibrary;
        hint.textContent = 'Creating in: ' + loc;
        hint.style.display = 'block';
    }
    document.getElementById('folder-name').value = '';
    document.getElementById('folder-modal').classList.add('show');
    document.getElementById('folder-name').focus();
}

function showCreateReelModal() {
    populateLibrarySelect('reel-library');
    document.getElementById('reel-modal').classList.add('show');
}

function populateLibrarySelect(id) {
    const sel = document.getElementById(id);
    sel.innerHTML = libraries.map(l => '<option value="'+esc(l.name)+'">'+esc(l.name)+'</option>').join('');
    if (currentLibrary) sel.value = currentLibrary;
}

async function doCreateFolder() {
    const name = document.getElementById('folder-name').value.trim();
    if (!name) return alert('Name required');
    closeModal('folder-modal');
    const lib = currentLibrary || document.getElementById('folder-library').value;
    const params = {library: lib, name};
    // If we're inside a folder, pass the parent path
    const parentPath = getCurrentFolderPath();
    if (parentPath) params.parent = parentPath;
    try {
        await api('create_folder', params);
        reloadLibraryTree();
    } catch (e) { alert('Error: ' + e.message); }
}

async function doCreateReel() {
    const lib = document.getElementById('reel-library').value;
    const name = document.getElementById('reel-name').value.trim();
    if (!name) return alert('Name required');
    closeModal('reel-modal');
    try { await api('create_reel', {library: lib, name}); reloadLibraryTree(); }
    catch (e) { alert('Error: ' + e.message); }
}

function closeModal(id) {
    document.getElementById(id).classList.remove('show');
}

document.querySelectorAll('.modal-overlay').forEach(el => {
    el.addEventListener('click', e => { if (e.target === el) el.classList.remove('show'); });
});

// ===========================================================================
// Search
// ===========================================================================
let searchTimeout = null;

function debouncedSearch() {
    clearTimeout(searchTimeout);
    const q = document.getElementById('search-input').value.trim();
    if (!q) { document.getElementById('search-results').style.display = 'none'; return; }
    searchTimeout = setTimeout(() => doSearch(), 400);
}

async function doSearch() {
    const q = document.getElementById('search-input').value.trim();
    if (!q) return;
    try {
        const results = await api('find_by_name', {name: q});
        const c = document.getElementById('search-results');
        if (!results.length) {
            c.innerHTML = '<div class="empty" style="padding:8px;">No results</div>';
        } else {
            c.innerHTML = results.slice(0, 20).map(r =>
                '<div class="tree-item" style="padding:6px 12px;">' +
                    '<span class="tree-label">'+esc(r.name)+'</span>' +
                    '<span class="tree-count">'+esc(r.type)+'</span>' +
                '</div>'
            ).join('');
        }
        c.style.display = 'block';
    } catch (e) {
        const c = document.getElementById('search-results');
        c.innerHTML = '<div class="empty" style="padding:8px;">Error: '+esc(e.message)+'</div>';
        c.style.display = 'block';
    }
}

document.addEventListener('click', e => {
    if (!e.target.closest('.search-container'))
        document.getElementById('search-results').style.display = 'none';
});

// ===========================================================================
// Skills panel (left sidebar)
// ===========================================================================
// The assistant's skills that are about Flame (Claude Code, ~/.claude/skills of the
// user running Flame): the site's shared skills and the user's own whose SKILL.md
// mentions Flame or uses Firestorm's tools. Other skills, such as those from the
// user's account or unrelated tool kits, aren't shown. Refresh first links any new
// shared skills. Click a name to copy "/name" for the assistant.

const SFOLDED_KEY = 'firestormSkillsFolded';
let sFolded = {};
try { sFolded = JSON.parse(localStorage.getItem(SFOLDED_KEY) || '{}') || {}; } catch {}

async function refreshSkills() {
    const body = document.getElementById('skills-body');
    let data;
    try {
        data = await api('get_skills');
        if (data.shared_folder_ok) {
            let synced = null;
            try { synced = await api('sync_skills'); } catch {}   // refused while read-only
            if (synced && (synced.linked.length || synced.removed.length)) data = await api('get_skills');
        }
    } catch (e) {
        body.innerHTML = '<div class="empty">' + (/Unknown action/.test(e.message)
            ? 'Flame is running an older bridge. Restart Flame to see skills.'
            : 'Error: ' + esc(e.message)) + '</div>';
        return;
    }
    const skills = data.skills.slice().sort((a, b) => a.name.localeCompare(b.name));
    // An older bridge doesn't send flame: judge by the name and description instead
    const FLAME = /\b(flame|firestorm|logik|wiretap|autodesk)\b|mcp__firestorm/i;
    const aboutFlame = s => s.flame !== undefined ? s.flame : FLAME.test(s.name + ' ' + (s.description || ''));
    const groups = [];   // {key, title, list, folded by default}
    if (data.shared_folder) groups.push({key: 'shared', title: 'Shared', list: skills.filter(s => s.source === 'shared'), fold: false});
    groups.push({key: 'mine', title: data.shared_folder ? 'Mine' : 'My Flame skills',
                 list: skills.filter(s => s.source === 'personal' && aboutFlame(s)), fold: false});

    const canShare = !!data.shared_folder;
    const row = s => {
        const tags = [];
        if (s.source === 'shared' && !s.linked) tags.push('<span class="skill-tag warn" title="You have your own skill with this folder name, so the shared one is not linked">not linked</span>');
        if (s.conflict) tags.push('<span class="skill-tag warn" title="A shared skill has the same folder name; yours is the one in use">also shared</span>');
        const share = canShare && s.source === 'personal' && !s.conflict
            ? '<button class="btn sm skill-share" data-folder="'+esc(s.folder)+'" title="Move this skill to the shared folder so every Firestorm user gets it">Share</button>' : '';
        return '<div class="skill" title="'+esc(s.description || '(no description)')+'">' +
            '<span class="skill-name" data-name="'+esc(s.name)+'">'+esc(s.name)+'</span>' + tags.join('') + share +
        '</div>';
    };
    const isFolded = g => g.key in sFolded ? sFolded[g.key] : g.fold;
    body.innerHTML =
        (data.shared_folder && !data.shared_folder_ok
            ? '<div class="skill-note">The shared skills folder isn’t there yet: '+esc(data.shared_folder)+'. Sharing a skill creates it.</div>' : '') +
        (!data.shared_folder
            ? '<div class="skill-note">No shared skills folder. To share skills between users, set <code>skills_folder</code> in firestorm_config.json.</div>' : '') +
        groups.map(g =>
            '<div class="rfolder sgroup'+(isFolded(g) ? ' folded' : '')+'" data-key="'+esc(g.key)+'">' +
                '<div class="rfolder-head rfolder-fold">' +
                    '<span class="disc'+(isFolded(g) ? '' : ' open')+'">&#9654;</span>' +
                    '<span class="rfolder-name">'+esc(g.title)+'</span>' +
                    '<span class="tree-count">'+g.list.length+'</span>' +
                '</div>' +
                (g.list.length ? g.list.map(row).join('')
                    : '<div class="skill empty-row">'+(g.key === 'shared' ? 'Nothing shared yet' : 'No Flame skills yet')+'</div>') +
            '</div>'
        ).join('') +
        '<div class="rnode-status skill-status"></div>';

    const status = body.querySelector('.skill-status');
    body.querySelectorAll('.sgroup .rfolder-fold').forEach(head => head.addEventListener('click', () => {
        const g = head.closest('.sgroup');
        const folded = g.classList.toggle('folded');
        head.querySelector('.disc').classList.toggle('open', !folded);
        sFolded[g.dataset.key] = folded;
        try { localStorage.setItem(SFOLDED_KEY, JSON.stringify(sFolded)); } catch {}
    }));
    body.querySelectorAll('.skill-name').forEach(el => el.addEventListener('click', async () => {
        const text = '/' + el.dataset.name;
        try { await navigator.clipboard.writeText(text); status.textContent = 'Copied ' + text; }
        catch { status.textContent = 'Type ' + text + ' in your assistant'; }
    }));
    body.querySelectorAll('.skill-share').forEach(btn => btn.addEventListener('click', async e => {
        e.stopPropagation();
        const folder = btn.dataset.folder;
        if (!confirm('Share "' + folder + '" with everyone using Firestorm here?\n\nIt moves to ' + data.shared_folder +
                     ', a link takes its place, and other users get it the next time their bridge syncs.')) return;
        try {
            await api('share_skill', {name: folder});
            await refreshSkills();
            document.querySelector('#skills-body .skill-status').textContent = 'Shared "' + folder + '".';
        } catch (e) {
            status.textContent = 'Not shared: ' + e.message;
        }
    }));
}

// ===========================================================================
// Resizable splitters
// ===========================================================================
function initSplitters() {
    const hSplitter = document.getElementById('h-splitter');
    const leftPane = document.getElementById('left-pane');
    let hDrag = false;
    hSplitter.addEventListener('mousedown', e => {
        hDrag = true; hSplitter.classList.add('dragging');
        document.body.style.cursor = 'col-resize';
        document.body.style.userSelect = 'none';
        e.preventDefault();
    });
    document.addEventListener('mousemove', e => {
        if (!hDrag) return;
        leftPane.style.width = Math.max(200, Math.min(600, e.clientX)) + 'px';
    });
    document.addEventListener('mouseup', () => {
        if (hDrag) {
            hDrag = false; hSplitter.classList.remove('dragging');
            document.body.style.cursor = ''; document.body.style.userSelect = '';
        }
    });

    // Between the Project and Batch Groups panel and Skills, and between Skills and
    // the Action Log. Each sets the height of the panel above it, as a share of the
    // left pane, remembered in this browser.
    const leftSplit = (splitter, panel, key) => {
        const set = pct => { panel.style.flex = 'none'; panel.style.height = pct + '%'; };
        try {
            const saved = parseFloat(localStorage.getItem(key));
            if (saved >= 5 && saved <= 85) set(saved);
        } catch {}
        let drag = false, pct = null;
        splitter.addEventListener('mousedown', e => {
            drag = true; splitter.classList.add('dragging');
            document.body.style.cursor = 'row-resize';
            document.body.style.userSelect = 'none';
            e.preventDefault();
        });
        document.addEventListener('mousemove', e => {
            if (!drag) return;
            const pane = leftPane.getBoundingClientRect(), top = panel.getBoundingClientRect().top;
            pct = Math.max(5, Math.min(85, ((e.clientY - top) / pane.height) * 100));
            set(pct);
        });
        document.addEventListener('mouseup', () => {
            if (!drag) return;
            drag = false; splitter.classList.remove('dragging');
            document.body.style.cursor = ''; document.body.style.userSelect = '';
            if (pct != null) { try { localStorage.setItem(key, String(pct)); } catch {} }
        });
    };
    leftSplit(document.getElementById('left-v-splitter'), document.getElementById('left-top-panel'), 'firestormLeftSplit');
    leftSplit(document.getElementById('skills-v-splitter'), document.getElementById('skills-panel'), 'firestormSkillsSplit');

    const vSplitter = document.getElementById('v-splitter');
    const desktopPanel = document.getElementById('desktop-panel');
    const rightPane = document.getElementById('right-pane');
    let vDrag = false;
    vSplitter.addEventListener('mousedown', e => {
        vDrag = true; vSplitter.classList.add('dragging');
        document.body.style.cursor = 'row-resize';
        document.body.style.userSelect = 'none';
        e.preventDefault();
    });
    document.addEventListener('mousemove', e => {
        if (!vDrag) return;
        const rect = rightPane.getBoundingClientRect();
        const offset = e.clientY - rect.top;
        const pct = Math.max(10, Math.min(85, (offset / rect.height) * 100));
        desktopPanel.style.flex = 'none';
        desktopPanel.style.height = pct + '%';
    });
    document.addEventListener('mouseup', () => {
        if (vDrag) {
            vDrag = false; vSplitter.classList.remove('dragging');
            document.body.style.cursor = ''; document.body.style.userSelect = '';
        }
    });
}

// ===========================================================================
// Keyboard shortcuts
// ===========================================================================
document.addEventListener('keydown', e => {
    if ((e.metaKey || e.ctrlKey) && e.key === 'k') {
        e.preventDefault();
        document.getElementById('search-input').focus();
    }
    if (e.key === 'Escape') {
        document.querySelectorAll('.modal-overlay.show').forEach(el => el.classList.remove('show'));
        document.getElementById('context-menu').style.display = 'none';
        document.getElementById('search-results').style.display = 'none';
    }
    if ((e.metaKey || e.ctrlKey) && e.key === 'r') {
        e.preventDefault();
        refreshAll();
    }
    if ((e.metaKey || e.ctrlKey) && e.key === 'i') {
        e.preventDefault();
        showImportModal();
    }
});

// ===========================================================================
// Utility
// ===========================================================================
function esc(s) {
    if (!s) return '';
    return String(s).replace(/&/g,'&amp;').replace(/</g,'&lt;').replace(/>/g,'&gt;').replace(/"/g,'&quot;').replace(/'/g,'&#39;');
}

// ===========================================================================
// Refresh all + init
// ===========================================================================
async function refreshAll() {
    await Promise.all([refreshProject(), refreshBatch(), refreshSkills(), refreshDesktop(), refreshLibrary(), refreshLog()]);
}

updateStatus();
refreshAll();
initSplitters();
setInterval(updateStatus, 5000);
setInterval(refreshLog, 3000);
