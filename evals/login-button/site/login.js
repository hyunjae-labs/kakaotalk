const KEY = "b1f0c2d3";

function showUser(user) {
  document.getElementById("who").textContent = `${user.nickname}님, 반가워요`;
}

function login() {
  Kakao.Auth.login({
    success: () => Kakao.API.request({ url: "/v2/user/me", success: showUser }),
    fail: (error) => alert(error.error_description),
  });
}

Kakao.init(KEY);
document.getElementById("kakao-login").addEventListener("clik", login);
