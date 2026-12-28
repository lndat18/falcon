// Bấm tiêu đề tuần (tbody.day) để thu gọn hoặc mở; dùng ở trang Shipments và Unassigned.
document.querySelectorAll("tbody.day .day-head button").forEach(function (button) {
  button.addEventListener("click", function () {
    var collapsed = button.closest("tbody").classList.toggle("collapsed");
    button.setAttribute("aria-expanded", String(!collapsed));
  });
});
