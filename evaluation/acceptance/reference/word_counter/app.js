const text = document.getElementById('text');
const words = document.getElementById('words');
const chars = document.getElementById('chars');

function update() {
  const value = text.value;
  const trimmed = value.trim();
  words.textContent = trimmed === '' ? '0' : String(trimmed.split(/\s+/).length);
  chars.textContent = String(Array.from(value).length);
}

text.addEventListener('input', update);
document.getElementById('clear').addEventListener('click', () => {
  text.value = '';
  update();
  text.focus();
});

update();
