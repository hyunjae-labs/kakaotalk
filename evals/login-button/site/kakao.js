// The part of the Kakao JavaScript SDK that this page uses.
window.Kakao = {
  init(key) {
    this.key = key;
  },
  Auth: { login: ({ success }) => success({ access_token: "local" }) },
  API: { request: ({ success }) => success({ nickname: "하나" }) },
};
