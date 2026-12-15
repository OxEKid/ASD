const labs = document.getElementById('labs');
const total = document.getElementById('plan-total');

function updatePlan() {
  const names = new Set();
  let sum = 0n;
  let valid = true;
  for (const [index, row] of Array.from(labs.children).entries()) {
    const name = row.querySelector('[name=lab]');
    const maximum = row.querySelector('[name=maximum]');
    row.querySelector('button').setAttribute('aria-label', 'Убрать строку ' + (index + 1));
    name.placeholder = 'ЛР' + (index + 1);
    const key = name.value.trim().toLowerCase();
    name.setCustomValidity(key && names.has(key) ? 'Это название уже используется.' : '');
    names.add(key);
    const integer = /^[0-9]+$/.test(maximum.value);
    maximum.setCustomValidity(integer ? '' : 'Введите целое число от нуля.');
    if (integer) sum += BigInt(maximum.value);
    else valid = false;
  }
  total.value = 'Работ ' + labs.children.length + (valid ? ' · Максимум баллов ' + sum : '');
}

document.getElementById('add-lab').addEventListener('click', () => {
  const row = labs.firstElementChild.cloneNode(true);
  row.querySelectorAll('input').forEach(input => { input.value = ''; });
  labs.append(row);
  updatePlan();
  row.querySelector('input').focus();
});
labs.addEventListener('click', event => {
  if (event.target.matches('button') && labs.children.length > 1) {
    event.target.closest('.lab-row').remove();
    updatePlan();
  }
});
labs.addEventListener('input', updatePlan);
updatePlan();
