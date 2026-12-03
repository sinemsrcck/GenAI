const form = document.getElementById('tip-form');
const error = document.getElementById('error');
const result = document.getElementById('result');

function readNumber(id) {
  const raw = document.getElementById(id).value.trim();
  return raw === '' ? NaN : Number(raw);
}

function toCents(value) {
  return (Math.round(value * 100) / 100).toFixed(2);
}

form.addEventListener('submit', (event) => {
  event.preventDefault();
  const bill = readNumber('bill');
  const tip = readNumber('tip');
  const people = readNumber('people');
  const valid = bill > 0 && tip >= 0 && Number.isInteger(people) && people >= 1;
  error.hidden = valid;
  result.hidden = !valid;
  if (!valid) return;
  const total = bill * (1 + tip / 100);
  document.querySelector('[data-testid="total-amount"]').textContent = toCents(total);
  document.querySelector('[data-testid="per-person"]').textContent = toCents(total / people);
});
