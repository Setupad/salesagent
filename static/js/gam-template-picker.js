(() => {
    const picker = document.getElementById('gam-template-picker');
    const choices = document.getElementById('gam-template-choices');
    const loaded = document.getElementById('gam-template-loaded');
    const refresh = document.getElementById('gam-template-refresh');
    const add = document.getElementById('gam-template-add');
    const status = document.getElementById('gam-template-status');
    const details = document.getElementById('gam-template-details');
    const saved = JSON.parse(picker.dataset.saved);
    let catalog = new Map(saved.map(template => [template.id, template]));
    const selected = new Set(catalog.keys());
    let available = new Set();

    function render() {
        choices.replaceChildren(new Option('Select a template', ''));
        for (const id of available) {
            if (selected.has(id)) continue;
            const template = catalog.get(id);
            choices.add(new Option(`${template.name} (${id})`, id));
        }
        add.disabled = true;
        details.replaceChildren();
        for (const id of selected) {
            const template = catalog.get(id);
            const fields = template.variables.map(variable =>
                `${variable.label || variable.name} (${variable.kind}${variable.required ? ', required' : ''})`
            );
            const item = document.createElement('li');
            const label = `${template.name} (${id})${!loaded.disabled && !available.has(id) ? ' - unavailable' : ''}`;
            item.textContent = fields.length ? `${label}: ${fields.join(', ')} ` : `${label} `;
            const input = document.createElement('input');
            input.type = 'hidden';
            input.name = 'gam_template_ids';
            input.value = id;
            input.disabled = loaded.disabled;
            const remove = document.createElement('button');
            remove.type = 'button';
            remove.textContent = 'Remove';
            remove.setAttribute('aria-label', `Remove ${template.name}`);
            remove.disabled = loaded.disabled;
            remove.addEventListener('click', () => {
                selected.delete(id);
                render();
                choices.focus();
            });
            item.append(input, remove);
            details.append(item);
        }
    }

    async function loadTemplates() {
        refresh.disabled = true;
        status.textContent = 'Loading creative templates from GAM…';
        try {
            const response = await fetch(picker.dataset.catalogUrl, { credentials: 'same-origin' });
            if (!response.ok) throw new Error('GAM catalog unavailable');
            const { templates } = await response.json();
            available = new Set(templates.map(template => template.id));
            catalog = new Map([...catalog.values(), ...templates].map(template => [template.id, template]));
            choices.disabled = false;
            loaded.disabled = false;
            status.textContent = templates.length ? '' : 'GAM has no active custom creative templates.';
            render();
        } catch {
            status.textContent = 'Could not load creative templates from GAM. Try again.';
        } finally {
            refresh.disabled = false;
        }
    }

    render();
    choices.addEventListener('change', () => { add.disabled = !choices.value; });
    add.addEventListener('click', () => {
        if (!available.has(choices.value)) return;
        selected.add(choices.value);
        render();
        choices.focus();
    });
    refresh.addEventListener('click', loadTemplates);
    loadTemplates();
})();
