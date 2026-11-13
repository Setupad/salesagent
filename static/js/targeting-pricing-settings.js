document.addEventListener('DOMContentLoaded', () => {
    const section = document.getElementById('targeting-pricing-settings');
    if (!section) return;

    const list = section.querySelector('#targeting-pricing-rule-list');
    const template = section.querySelector('#targeting-pricing-rule-template');
    section.querySelector('#add-targeting-pricing-rule').addEventListener('click', () => {
        const ruleId = crypto.randomUUID();
        const fragment = template.content.cloneNode(true);
        fragment.querySelectorAll('*').forEach(element => {
            for (const attribute of [...element.attributes]) {
                if (attribute.value.includes('__RULE_ID__')) {
                    element.setAttribute(attribute.name, attribute.value.replaceAll('__RULE_ID__', ruleId));
                }
            }
        });
        list.appendChild(fragment);
        list.lastElementChild.querySelector('input').focus();
    });
    list.addEventListener('click', event => {
        const button = event.target.closest('[data-remove-targeting-rule]');
        if (!button) return;
        button.closest('.targeting-pricing-rule').remove();
        section.querySelector('#add-targeting-pricing-rule').focus();
    });
});