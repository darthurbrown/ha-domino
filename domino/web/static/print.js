const button = document.querySelector("#print-now");
if (button) {
  button.addEventListener("click", () => {
    window.print();
  });
}
