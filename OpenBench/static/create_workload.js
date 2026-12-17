
var config   = JSON.parse(document.getElementById('json-config'  ).textContent);
var engines  = JSON.parse(document.getElementById('json-engines' ).textContent);
var networks = JSON.parse(document.getElementById('json-networks').textContent);
var repos    = JSON.parse(document.getElementById('json-repos'   ).textContent);

var workload_type = null; // TEST, TUNE, or DATAGEN. Set by change_engine()

// # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #
//                          ENGINES, AND FORM OPTIONS                         //
// # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #

function get_dev_engine() {
    const selection = document.getElementById('dev_engine');
    return selection.options[selection.selectedIndex].value;
}

function get_base_engine() {
    const selection = document.getElementById('base_engine');
    return selection.options[selection.selectedIndex].value;
}

function create_network_options(field_id, engine) {

    var has_default     = false;
    var network_options = document.getElementById(field_id);

    // Delete all existing Networks
    while (network_options.length)
        network_options.remove(0);

    // Add each Network that matches the given engine
    for (const network of networks) {

        if (network.engine !== engine)
            continue;

        var opt      = document.createElement('option');
        opt.text     = network.name;
        opt.value    = network.sha256;
        opt.selected = network.default;
        network_options.add(opt)

        has_default = has_default || network.default;
    }

    { // Add a None option and set it to default if there was not one yet
        var opt       = document.createElement('option');
        opt.text      = 'None';
        opt.value     = '';
        opt.selected  = !has_default;
        network_options.add(opt);
    }
}

function set_engine(engine, target) {

    document.getElementById(target + '_engine').value = engine;
    document.getElementById(target + '_repo'  ).value = repos[engine] || engines[engine].source

    create_network_options(target + '_network', engine);
}

function change_engine(engine, target, type) {

    workload_type = type;
    set_engine(engine, target);

    // The presets belong to the Dev Engine. Any edit in progress is abandoned
    if (target == 'dev') {
        preset_edit = null;
        render_presets();
    }

    if (target == 'dev' && (type == 'TEST' || type == 'DATAGEN'))
        set_engine(engine, 'base');

    set_option('scale_nps', engines[engine].nps);
    set_option('scale_method', type == 'TUNE' ? 'DEV' : 'BASE');

    autofill_benches();
}

function set_option(option_name, option_value) {

    const element = document.getElementById(option_name);

    if (element == null)
        console.log(option_name + ' was not found.');

    else if (element.tagName.toLowerCase() != 'select') {

        element.value = option_value;

        if (option_name == 'test_max_games') {
            document.getElementById('test_mode').value = "GAMES";
            document.getElementById('test_bounds').value = 'N/A';
            document.getElementById('test_confidence').value = 'N/A';
        }

        if (option_name == 'test_bounds' || option_name == 'test_confidence') {
            document.getElementById('test_mode').value = "SPRT";
            document.getElementById('test_max_games').value = 'N/A';
        }
    }

    else {
        for (let i = 0; i < element.options.length; i++)
            if (element.options[i].text === option_value || element.options[i].value === option_value)
                element.value = element.options[i].value;
    }
}

function restore_form(fields, workload_type) {

    // Fills the form back in with what was sent, after the server refused the Workload
    if (!fields)
        return;

    // The Engines first, since choosing one lists its Networks and sets its Repository
    if (Object.hasOwn(engines, fields.dev_engine || ''))
        change_engine(fields.dev_engine, 'dev', workload_type);

    if (Object.hasOwn(engines, fields.base_engine || '') && document.getElementById('base_engine'))
        change_engine(fields.base_engine, 'base', workload_type);

    for (const [name, value] of Object.entries(fields)) {

        const element = document.getElementById(name);

        if (!element || element.name !== name)
            continue;

        // A choice that no longer exists, like a deleted Network, keeps the preset's choice
        if (element.tagName.toLowerCase() == 'select' && ![...element.options].some(opt => opt.value === value))
            continue;

        element.value = value;
    }

    // A Bench that came with its sha was autofilled, and may be autofilled again
    for (const target of ['dev', 'base']) {
        const bench = document.getElementById(target + '_bench');
        const sha   = document.getElementById(target + '_bench_sha');
        if (bench && sha && sha.value)
            bench_autofill[target].filled = bench.value.trim();
    }

    check_same_bench();
}

// Bench autofill, see views.api_bench(). Lookups only start once the form is used, since a
// lookup on every page view would spend Github's API requests on the preset's Base Branch.
var bench_autofill = {
    active : false,
    dev    : { filled : null, lookup : 0 }, // The Bench autofill_bench() filled in, and its latest lookup
    base   : { filled : null, lookup : 0 },
};

// 'engine|repo|branch' -> { sha, message_bench, time }. For a minute, a branch is not resolved again,
// e.g. for another Network or a preset. The sha sent along with the Bench guards against a branch that
// moved on meanwhile, since the server then ignores the Bench filled in for the older commit.
var bench_commits    = {};
const BENCH_COMMIT_TTL = 60 * 1000;

function setup_bench_autofill() {

    // Look the Bench up again whenever something it depends on changes. The first change
    // looks up both sides, since the presets fill in the Base Branch before that.
    for (const target of ['dev', 'base'])
        for (const field of ['branch', 'repo', 'network'])
            document.getElementById(target + '_' + field)?.addEventListener('change', function () {
                if (bench_autofill.active) return autofill_bench(target);
                bench_autofill.active = true;
                autofill_benches();
            });

    for (const target of ['dev', 'base']) {

        const bench = document.getElementById(target + '_bench');
        const sha   = document.getElementById(target + '_bench_sha');

        // A Bench typed in by hand is sent as it is, without the sha of an autofilled one
        bench?.addEventListener('input', function () {
            if (sha && this.value.trim() != bench_autofill[target].filled) sha.value = '';
        });

        // Clearing the Bench by hand asks for it to be filled in again
        bench?.addEventListener('input', check_same_bench);

        bench?.addEventListener('change', function () {
            if (this.value.trim()) return;
            this.value = 'Autofill';
            bench_autofill.active = true;
            autofill_bench(target);
        });
    }
}

function autofill_benches() {

    if (!bench_autofill.active)
        return;

    autofill_bench('dev');
    autofill_bench('base');
}

function autofill_bench(target) {

    // Fills in the Bench that the server would use for 'Autofill': the one of an earlier
    // Workload of the same commit and Network, or else the one in the commit message
    const state  = bench_autofill[target];
    const bench  = document.getElementById(target + '_bench');
    const branch = document.getElementById(target + '_branch');
    const sha    = document.getElementById(target + '_bench_sha');

    if (!bench || !branch)
        return;

    // Answers to any earlier lookup are stale from here on
    const lookup = ++state.lookup;

    // Never replace a Bench that was typed in by hand
    const value = bench.value.trim();
    if (value && value.toLowerCase() != 'autofill' && value != state.filled)
        return;

    bench.value  = 'Autofill';
    bench.title  = '';
    state.filled = null;
    if (sha) sha.value = '';

    const name = branch.value.trim();
    if (!name)
        return;

    const engine  = document.getElementById(target + '_engine').value;
    const repo    = document.getElementById(target + '_repo').value.trim();
    const network = document.getElementById(target + '_network').value;
    const key     = [engine, repo, name].join('|');
    const commit  = bench_commits[key];
    const cached  = commit && Date.now() - commit.time < BENCH_COMMIT_TTL ? commit : null;

    const params = new URLSearchParams({ engine : engine, repo : repo, network : network, branch : name });
    if (cached) params.set('sha', cached.sha);

    fetch('/api/bench/?' + params.toString(), { credentials : 'same-origin' })
        .then(response => response.json())
        .then(data => {

            // A newer lookup was started, or the Bench was typed in meanwhile
            if (lookup != state.lookup || bench.value.trim().toLowerCase() != 'autofill')
                return;

            if (data.error || !data.sha) {
                bench.title = data.error || '';
                return;
            }

            // The commit's Bench is kept for every Network, but only fills in for the default one
            if (!cached)
                bench_commits[key] = { sha : data.sha, message_bench : data.message_bench, time : Date.now() };

            const message_bench = data.message_applies === false ? null : (cached ? cached.message_bench : data.message_bench);
            const short         = data.sha.substring(0, 8);

            if (data.known) {
                bench.value = String(data.known.bench);
                bench.title = 'Carried over from ' + data.known.workload.type + ' #' + data.known.workload.id
                            + ', which ran ' + short + ' with this Network';
            }

            else if (message_bench) {
                bench.value = String(message_bench);
                bench.title = 'From the commit message of ' + short;
            }

            else {
                bench.title = data.message_applies === false
                    ? 'The Bench in the commit message was measured with another Network, so give the Bench with this one'
                    : 'Unable to parse a Bench for ' + name;
                return;
            }

            state.filled = bench.value;
            if (sha) sha.value = data.sha;
            check_same_bench();
        })
        .catch(() => {}); // The server still autofills it when the form is sent
}

// Non-regression bounds, offered when Dev and Base share their Bench, see OpenBench/workloads/checks.py
const SAME_BENCH_BOUNDS = '[-3.00, 1.00]';

function check_same_bench() {

    // A Dev with the Bench of its Base very likely changes nothing functional, and only has
    // to show that it loses nothing. The server keeps the same warning on the Test's page.
    const fields = ['engine', 'bench', 'options', 'network', 'branch'].map(field => [
        document.getElementById('dev_' + field), document.getElementById('base_' + field)]);

    if (fields.some(([dev, base]) => !dev || !base) || !document.getElementById('test_bounds'))
        return;

    const [engine, bench, options, network, branch] = fields.map(([dev, base]) => [dev.value.trim(), base.value.trim()]);
    const same = engine[0] == engine[1] && /^[0-9]+$/.test(bench[0]) && bench[0] == bench[1]
              && options[0] == options[1] && network[0] == network[1] && branch[0] && branch[0] != branch[1];

    let warning = document.getElementById('same-bench-warning');

    if (!same) {
        if (warning) warning.hidden = true;
        return;
    }

    if (!warning) {
        warning = document.createElement('div');
        warning.id = 'same-bench-warning';
        warning.className = 'warning-message';

        const text = document.createElement('span');
        text.textContent = 'Dev and Base have the same Bench, so the change is probably not functional. ';

        const button = document.createElement('a');
        button.className   = 'anchorbutton btn-yellow';
        button.textContent = 'Use non-regression bounds ' + SAME_BENCH_BOUNDS;
        button.onclick     = () => { document.getElementById('test_bounds').value = SAME_BENCH_BOUNDS; warning.hidden = true; };

        warning.append(text, button);
        document.querySelector('form').prepend(warning);
    }

    warning.hidden = document.getElementById('test_bounds').value == SAME_BENCH_BOUNDS;
}

function set_test_type() {

    // When swapping from SPRT -> FIXED, we disable test_bounds and test_confidence
    // When swapping from FIXED -> SPRT, we disable test_max_games
    //
    // SPRT fields return to the defaults written in the html. Fixed Games has none

    var selectA  = document.getElementById('test_mode');
    var mode     = selectA.options[selectA.selectedIndex].value;

    var bounds     = document.getElementById('test_bounds');
    var confidence = document.getElementById('test_confidence');
    var max_games  = document.getElementById('test_max_games');

    if (mode == 'SPRT') {
        bounds.value     = bounds.defaultValue;
        confidence.value = confidence.defaultValue;
        max_games.value  = 'N/A';
    }

    if (mode == 'GAMES') {
        bounds.value     = 'N/A';
        confidence.value = 'N/A';
        max_games.value  = 40000;
    }
}

// # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #
//                                  PRESETS                                   //
// # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # # #

// A preset is a named set of form values, kept per Engine, for each type of
// workload. They are either global, or owned by the User, who alone sees them.
//
// Which values are saved is decided by the Server, which drops anything that is
// not a valid preset key. Repository links, for example, are never kept.

var preset_scope = 'user'; // 'user' or 'global'. What Save and Edit work on
var preset_edit  = null;   // While editing: { scope, order : [names], deleted : [names] }

// ---- Reading presets ---------------------------------------------------------

function get_presets(engine = get_dev_engine()) {
    return engines[engine][workload_type.toLowerCase() + '_presets'] || {};
}

function set_presets(presets) {
    engines[get_dev_engine()][workload_type.toLowerCase() + '_presets'] = presets;
}

function is_users_preset(preset) {
    return preset.owner != null;
}

function preset_names(scope) {

    // In button order. Presets that were never ordered, have no index, and go last
    const presets = get_presets();
    const index   = (name) => presets[name].index ?? Infinity;

    return Object.keys(presets)
        .filter((name) => is_users_preset(presets[name]) == (scope == 'user'))
        .sort((a, b) => (index(a) - index(b)) || a.localeCompare(b));
}

function all_preset_names() {
    return preset_names('global').concat(preset_names('user')); // The order of the buttons
}

// ---- Applying presets --------------------------------------------------------

function apply_first_preset() {

    // Run when the page opens, so that the form starts off filled in
    const names = all_preset_names();

    if (names.length)
        apply_preset(names[0]);

    // What the form opens with is the baseline that init_collapsible_sections()
    // compares against, so the preset's own values do not open a section
    for (const input of document.querySelectorAll('#content .form [data-default]'))
        input.dataset.default = input.value;
}

// Index and owner only organize the buttons. The Dev Branch is specific to the
// work at hand, so a preset must never overwrite what the User has typed in
const PRESET_NEVER_APPLIED = ['index', 'owner', 'dev_branch'];

function apply_preset(name) {

    const settings = get_presets()[name];

    for (const option in settings)
        if (!PRESET_NEVER_APPLIED.includes(option))
            set_option(option, settings[option]);

    // For cross-engine tests, keep the original Hash/Threads, but
    // add any other settings that might be specific to the engine
    if (workload_type == 'TEST' || workload_type == 'DATAGEN')
        retain_specific_options(get_presets(get_base_engine())[name] || {});

    // The preset may have changed a Branch or Network, see setup_bench_autofill()
    autofill_benches();
}

function retain_specific_options(settings) {

    // This is not applicable for self-play
    if (get_dev_engine() == get_base_engine() || settings.base_options === undefined)
        return;

    // Take the Base Engine's own options, but with the Threads and Hash of the Dev Options
    const dev_options = document.getElementById('dev_options').value;
    let base_options  = settings.base_options;

    for (const option of ['Threads', 'Hash']) {

        const value = dev_options.match(new RegExp('\\b' + option + '\\s*=\\s*(\\d+)\\b'));

        if (value)
            base_options = base_options.replace(new RegExp('\\b' + option + '\\s*=\\s*\\d+\\b', 'g'), option + '=' + value[1]);
    }

    set_option('base_options', base_options);

    // Retain the base engine's original base_branch, instead of letting the dev engine override
    if (settings.base_branch !== undefined)
        set_option('base_branch', settings.base_branch);
}

// ---- Talking to the Server ---------------------------------------------------

async function post_presets(action, body) {

    const url = '/api/presets/' + encodeURIComponent(get_dev_engine()) + '/'
              + workload_type.toLowerCase() + '/' + action;

    const response = await fetch(url, {
        method      : 'POST',
        credentials : 'same-origin',
        headers     : {
            'Content-Type' : 'application/json',
            'X-CSRFToken'  : document.querySelector('[name=csrfmiddlewaretoken]').value,
        },
        body : JSON.stringify(body),
    });

    // Successful replies are the presets as the Server now holds them, in order
    let data = {};
    try { data = await response.json(); } catch (e) {}
    return { ok : response.ok, status : response.status, data : data };
}

function collect_current_settings() {

    // Every field on the form that has an id. Fields holding N/A do not apply to
    // the current mode, such as the bounds of an SPRT while playing Fixed Games
    let settings = {};

    for (const element of document.querySelectorAll('#content form input[id], #content form select[id], #content form textarea[id]'))
        if (element.value != 'N/A' && element.id != 'dev_branch')
            settings[element.id] = element.value;

    return settings;
}

async function save_preset(scope, name, overwrite) {

    if (name === undefined) {
        name = window.prompt('Name for the new ' + (scope == 'global' ? 'global ' : '') + 'preset:');
        if (name === null)
            return;
    }

    const reply = await post_presets('', {
        scope     : scope,
        name      : name,
        settings  : collect_current_settings(),
        overwrite : !!overwrite,
    });

    if (reply.status == 409 && reply.data.error == 'exists') {
        if (window.confirm('A preset named "' + name + '" already exists. Replace it?'))
            save_preset(scope, name, true);
        return;
    }

    if (!reply.ok)
        return window.alert(reply.data.error == 'taken'
            ? 'The name "' + name + '" belongs to a preset that you are not able to replace.'
            : reply.data.error || 'Unable to save the preset.');

    set_presets(reply.data);
    render_presets();
}

async function finish_preset_edit() {

    const reply = await post_presets('order/', {
        scope  : preset_edit.scope,
        order  : preset_edit.order,
        delete : preset_edit.deleted,
    });

    if (!reply.ok)
        return window.alert(reply.data.error || 'Unable to save the changes.');

    set_presets(reply.data);
    preset_edit = null;
    render_presets();
}

// ---- Rendering the buttons ---------------------------------------------------

function make_button(text, onclick, ...classes) {

    // A button without an onclick is greyed out, and does nothing
    var btn       = document.createElement('button');
    btn.type      = 'button';
    btn.innerText = text;
    btn.onclick   = onclick;
    btn.disabled  = (onclick == null);
    btn.classList.add('anchorbutton', 'mt-1', ...classes);
    return btn;
}

function add_grid_button(grid, text, onclick, style) {

    // Four to a row. The button goes in a div, so that we can handle padding
    const column = grid.children.length % 4;

    var div = document.createElement('div');
    div.classList.add('col-half');

    if (column != 0) div.classList.add('pl-half');
    if (column != 3) div.classList.add('pr-half');

    div.appendChild(make_button(text, onclick, style, 'w-100'));
    grid.append(div);
    return div;
}

function render_presets() {

    const grid       = document.getElementById('test-mode-buttons');
    const can_global = !!engines[get_dev_engine()].can_edit_global;
    const presets    = get_presets();

    // The Workflow editor only applies presets. It has no form to save them from
    const editable   = document.getElementById('preset-edit-controls') != null;

    // Without permission for the global presets, we can only work on our own
    if (!can_global)
        preset_scope = 'user';

    // Global presets first. The ones being edited are shown in the edit's order
    const names = { global : preset_names('global'), user : preset_names('user') };

    if (preset_edit)
        names[preset_edit.scope] = preset_edit.order;

    grid.replaceChildren();

    for (const name of names.global.concat(names.user)) {

        const mine = is_users_preset(presets[name]);
        const div  = add_grid_button(grid, name,
            preset_edit ? null : () => apply_preset(name), mine ? 'btn-preset-user' : 'btn-preset');

        // Only the kind of preset being edited can be dragged around, or deleted
        if (preset_edit && mine == (preset_edit.scope == 'user'))
            make_preset_editable(div, name);
        else if (preset_edit)
            div.classList.add('out-of-scope');
    }

    // The next button saves the current setup, and greyed out ones complete the row
    if (editable)
        add_grid_button(grid, preset_scope == 'global' ? 'Save Global' : 'Save Personal',
            preset_edit ? null : () => save_preset(preset_scope), 'btn-start');

    while (grid.children.length % 4 != 0)
        add_grid_button(grid, '\u00a0', null, 'btn-empty');

    if (editable)
        render_preset_controls(can_global);
}

function render_preset_controls(can_global) {

    // Under the grid: a toggle for Personal/Global, then Edit, or Cancel and Done
    const controls = document.getElementById('preset-edit-controls');
    const is_global = (preset_scope == 'global');

    function add(text, onclick, ...classes) {
        controls.append(make_button(text, onclick, 'btn-edit', ...classes));
    }

    controls.replaceChildren();

    add(is_global ? 'Global' : 'Personal', (preset_edit || !can_global) ? null : () => {
        preset_scope = is_global ? 'user' : 'global';
        render_presets();
    }, is_global ? 'btn-preset' : 'btn-preset-user');

    if (preset_edit) {
        add('Cancel', () => { preset_edit = null; render_presets(); });
        add('Done', finish_preset_edit);
    }

    else {
        const order = preset_names(preset_scope);
        add('Edit', order.length == 0 ? null : () => {
            preset_edit = { scope : preset_scope, order : order, deleted : [] };
            render_presets();
        });
    }
}

function make_preset_editable(div, name) {

    // Dropping a button onto another puts it in that position
    div.classList.add('preset-slot');
    div.draggable = true;

    div.ondragstart = (event) => event.dataTransfer.setData('text/plain', name);
    div.ondragover  = (event) => event.preventDefault();

    div.ondrop = (event) => {
        event.preventDefault();

        const order   = preset_edit.order;
        const dragged = event.dataTransfer.getData('text/plain');

        if (dragged != name && order.includes(dragged)) {
            order.splice(order.indexOf(dragged), 1);
            order.splice(order.indexOf(name), 0, dragged);
            render_presets();
        }
    };

    // Deleted presets leave the order now, and are removed by the Server on Done
    const del     = document.createElement('button');
    del.type      = 'button';
    del.innerText = '\u00d7';
    del.title     = 'Delete ' + name;
    del.classList.add('preset-delete');

    del.onclick = () => {
        preset_edit.order.splice(preset_edit.order.indexOf(name), 1);
        preset_edit.deleted.push(name);
        render_presets();
    };

    div.appendChild(del);
}

function init_regex_selector(field_id, options_id, names_id) {

    // Show every possible value as a chip, grey until the user types a regex.
    // Then each chip turns green if the regex matches it, or red if not. An
    // empty or invalid regex leaves everything grey.

    var field   = document.getElementById(field_id);
    var holder  = document.getElementById(options_id);
    var names   = JSON.parse(document.getElementById(names_id).textContent);
    var chips   = [];

    for (const name of names) {
        var chip = document.createElement('span');
        chip.className   = 'regex-option';
        chip.textContent = name;
        holder.appendChild(chip);
        chips.push(chip);
    }

    function update() {

        var regex = null;

        try { regex = field.value ? new RegExp(field.value) : null; }
        catch (e) { regex = null; }

        for (const chip of chips)
            chip.className = 'regex-option' + (regex ? (regex.test(chip.textContent) ? ' match' : ' miss') : '');
    }

    field.addEventListener('input', update);
    update(); // The field may already hold a default

    // Browsers restore typed values when navigating back, which can happen
    // after the initial load, so refresh the chips once that has settled
    window.addEventListener('pageshow', update);
}

function init_collapsible_sections() {

    // Headings marked "collapsible" in the template toggle the rows that follow
    // them, up to the next heading. Those also marked "collapsed" start hidden.
    // Hidden inputs are still submitted with the form. A collapsed section is
    // opened if one of its inputs, marked with a data-default, no longer holds
    // that default, e.g. a value the browser restored after navigating back.
    // The defaults are updated by apply_first_preset() to what the form opens with.

    function apply(heading) {
        var hide = heading.classList.contains('collapsed');
        for (var el = heading.nextElementSibling; el && el.tagName !== 'H3'; el = el.nextElementSibling)
            el.style.display = hide ? 'none' : '';
    }

    function has_changed_input(heading) {
        for (var el = heading.nextElementSibling; el && el.tagName !== 'H3'; el = el.nextElementSibling)
            for (const input of el.querySelectorAll('[data-default]'))
                if (input.value !== input.dataset.default)
                    return true;
        return false;
    }

    for (const heading of document.querySelectorAll('#content .form h3.collapsible')) {

        heading.addEventListener('click', function () {
            heading.classList.toggle('collapsed');
            apply(heading);
        });

        window.addEventListener('pageshow', function () {
            if (has_changed_input(heading)) {
                heading.classList.remove('collapsed');
                apply(heading);
            }
        });

        apply(heading);
    }
}
