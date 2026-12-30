-- 회원 정보 테이블 (이메일, 전화번호는 승인 신청 폼에서 직접 입력받아 저장)
CREATE TABLE IF NOT EXISTS users (
  kakao_id TEXT PRIMARY KEY,
  nickname TEXT,
  real_name TEXT,
  email TEXT,
  phone TEXT,
  status TEXT NOT NULL DEFAULT 'pending', -- pending | approved | rejected
  created_at TEXT NOT NULL,
  updated_at TEXT NOT NULL
);

-- 로그인 세션 테이블
CREATE TABLE IF NOT EXISTS sessions (
  token TEXT PRIMARY KEY,
  kakao_id TEXT NOT NULL,
  expires_at INTEGER NOT NULL,
  FOREIGN KEY (kakao_id) REFERENCES users(kakao_id)
);

CREATE INDEX IF NOT EXISTS idx_users_status ON users(status);