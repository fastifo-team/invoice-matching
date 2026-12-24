/* Reads the invoice as soon as a file is chosen or dropped. Every page also works without this file. */
const form = document.querySelector("[data-add]");

if (form) {
  const file = form.querySelector("[type=file]");
  file.addEventListener("change", () => {
    if (file.files.length) form.requestSubmit();
  });
}
