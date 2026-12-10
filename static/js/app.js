document.addEventListener('DOMContentLoaded', () => {
  const input = document.querySelector('#cover-input');
  const preview = document.querySelector('#cover-preview');
  const fileName = document.querySelector('#file-name');
  if (input && preview) input.addEventListener('change', () => {
    const file = input.files && input.files[0];
    if (!file) return;
    fileName.textContent = file.name;
    if (!['image/jpeg', 'image/png', 'image/webp'].includes(file.type) || file.size > 5 * 1024 * 1024) {
      fileName.textContent = 'Choose a JPG, PNG, or WEBP under 5 MB';
      input.value = '';
      return;
    }
    preview.src = URL.createObjectURL(file);
  });
});
