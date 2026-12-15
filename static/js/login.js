(function () {
  document.querySelectorAll('.login-eye').forEach(function (eye) {
    var input = eye.parentElement.querySelector('input');
    eye.addEventListener('click', function () {
      var show = input.type === 'password';
      input.type = show ? 'text' : 'password';
      eye.setAttribute('aria-pressed', String(show));
      eye.setAttribute('aria-label', show ? 'Ẩn mật khẩu' : 'Hiện mật khẩu');
    });
  });

  var form = document.querySelector('form.login-form');
  if (!form) return;
  var submit = form.querySelector('button.login-submit');
  var label = submit.querySelector('span');
  var idleText = label.textContent;

  form.addEventListener('submit', function () {
    submit.disabled = true;
    label.textContent = 'Đang xử lý…';
  });

  function resetSubmit() {
    submit.disabled = false;
    label.textContent = idleText;
  }
  // Quay lại bằng nút Back (bfcache) thì nút không được kẹt ở trạng thái đang gửi.
  window.addEventListener('pageshow', resetSubmit);
  // liquid-transition.js đã kiểm tra trước: sai mật khẩu -> báo lỗi tại chỗ, xoá mật khẩu để nhập lại.
  form.addEventListener('liquid:retry', function () {
    resetSubmit();
    var password = form.querySelector('input[name="password"]');
    if (password) { password.value = ''; password.focus(); }
  });
})();
