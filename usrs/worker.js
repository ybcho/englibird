export default {
  async fetch(request, env) {
    const url = new URL(request.url);
    const origin = env.FRONTEND_ORIGIN || '*';
    const corsHeaders = {
      'Access-Control-Allow-Origin': origin,
      'Access-Control-Allow-Methods': 'GET, POST, OPTIONS',
      'Access-Control-Allow-Headers': 'Content-Type, Authorization',
    };

    if (request.method === 'OPTIONS') {
      return new Response(null, { status: 204, headers: corsHeaders });
    }

    const json = (data, status = 200) =>
      new Response(JSON.stringify(data), {
        status,
        headers: { 'Content-Type': 'application/json', ...corsHeaders },
      });

    async function getAuthUser() {
      const auth = request.headers.get('Authorization') || '';
      const token = auth.startsWith('Bearer ') ? auth.slice(7).trim() : '';
      if (!token) return null;
      const now = Math.floor(Date.now() / 1000);
      const row = await env.DB.prepare(
        `SELECT u.kakao_id, u.nickname, u.real_name, u.email, u.phone, u.status
         FROM sessions s
         JOIN users u ON s.kakao_id = u.kakao_id
         WHERE s.token = ? AND s.expires_at > ?`
      ).bind(token, now).first();
      return row || null;
    }

    try {
      // 1) 카카오 로그인 시작 (인가 코드 요청 리다이렉트)
      if (url.pathname === '/api/auth/kakao/login' && request.method === 'GET') {
        const redirectUri = `${url.origin}/api/auth/kakao/callback`;
        const frontReturn = url.searchParams.get('return') || `${origin}/englibook/index.html`;
        const state = encodeURIComponent(frontReturn);
        const kakaoAuthUrl =
          `https://kauth.kakao.com/oauth/authorize?client_id=${encodeURIComponent(env.KAKAO_CLIENT_ID)}` +
          `&redirect_uri=${encodeURIComponent(redirectUri)}&response_type=code&state=${state}`;
        return Response.redirect(kakaoAuthUrl, 302);
      }

      // 2) 카카오 로그인 콜백 → 세션 발급 후 프론트로 복귀
      if (url.pathname === '/api/auth/kakao/callback' && request.method === 'GET') {
        const code = url.searchParams.get('code');
        const returnUrl = decodeURIComponent(url.searchParams.get('state') || `${origin}/englibook/index.html`);
        if (!code) return json({ error: '인가 코드가 없습니다.' }, 400);

        const redirectUri = `${url.origin}/api/auth/kakao/callback`;
        const tokenRes = await fetch('https://kauth.kakao.com/oauth/token', {
          method: 'POST',
          headers: { 'Content-Type': 'application/x-www-form-urlencoded' },
          body: new URLSearchParams({
            grant_type: 'authorization_code',
            client_id: env.KAKAO_CLIENT_ID,
            redirect_uri: redirectUri,
            code,
          }),
        });
        const tokenData = await tokenRes.json();
        if (!tokenData.access_token) return json({ error: '카카오 토큰 발급 실패', detail: tokenData }, 401);

        const meRes = await fetch('https://kapi.kakao.com/v2/user/me', {
          headers: { Authorization: `Bearer ${tokenData.access_token}` },
        });
        const me = await meRes.json();
        const kakaoId = String(me.id);
        const nickname = me.properties?.nickname || '카카오사용자';
        const nowIso = new Date().toISOString();

        const existing = await env.DB.prepare('SELECT kakao_id FROM users WHERE kakao_id = ?')
          .bind(kakaoId).first();

        if (!existing) {
          const isAdmin = kakaoId === String(env.ADMIN_KAKAO_ID);
          await env.DB.prepare(
            `INSERT INTO users (kakao_id, nickname, status, created_at, updated_at)
             VALUES (?, ?, ?, ?, ?)`
          ).bind(kakaoId, nickname, isAdmin ? 'approved' : 'pending', nowIso, nowIso).run();
        }

        const sessionToken = crypto.randomUUID() + '-' + crypto.randomUUID();
        const expiresAt = Math.floor(Date.now() / 1000) + 60 * 60 * 24 * 7; // 7일
        await env.DB.prepare(
          'INSERT INTO sessions (token, kakao_id, expires_at) VALUES (?, ?, ?)'
        ).bind(sessionToken, kakaoId, expiresAt).run();

        const target = new URL(returnUrl);
        target.hash = `session=${sessionToken}`;
        return Response.redirect(target.toString(), 302);
      }

      // 3) 내 정보 & 승인 상태 확인
      if (url.pathname === '/api/me' && request.method === 'GET') {
        const user = await getAuthUser();
        if (!user) return json({ error: '로그인이 필요합니다.' }, 401);
        return json({
          ...user,
          isAdmin: user.kakao_id === String(env.ADMIN_KAKAO_ID),
        });
      }

      // 4) 가입 승인 신청 정보 제출 (이름, 이메일, 전화번호 직접 입력)
      if (url.pathname === '/api/users/apply' && request.method === 'POST') {
        const user = await getAuthUser();
        if (!user) return json({ error: '로그인이 필요합니다.' }, 401);
        const { real_name, email, phone } = await request.json();
        if (!real_name || !email || !phone) {
          return json({ error: '이름, 이메일, 전화번호를 모두 입력해 주세요.' }, 400);
        }
        await env.DB.prepare(
          `UPDATE users SET real_name = ?, email = ?, phone = ?, updated_at = ?
           WHERE kakao_id = ?`
        ).bind(real_name.trim(), email.trim(), phone.trim(), new Date().toISOString(), user.kakao_id).run();
        return json({ ok: true });
      }

      // 5) Admin 전용: 회원 목록 조회
      if (url.pathname === '/api/admin/users' && request.method === 'GET') {
        const user = await getAuthUser();
        if (!user || user.kakao_id !== String(env.ADMIN_KAKAO_ID)) {
          return json({ error: '관리자 권한이 없습니다.' }, 403);
        }
        const { results } = await env.DB.prepare(
          `SELECT kakao_id, nickname, real_name, email, phone, status, created_at
           FROM users ORDER BY created_at DESC`
        ).all();
        return json({ users: results || [] });
      }

      // 6) Admin 전용: 회원 승인 / 거절
      if (url.pathname === '/api/admin/users/status' && request.method === 'POST') {
        const user = await getAuthUser();
        if (!user || user.kakao_id !== String(env.ADMIN_KAKAO_ID)) {
          return json({ error: '관리자 권한이 없습니다.' }, 403);
        }
        const { kakao_id, status } = await request.json();
        if (!['approved', 'rejected', 'pending'].includes(status)) {
          return json({ error: '잘못된 상태값입니다.' }, 400);
        }
        await env.DB.prepare(
          'UPDATE users SET status = ?, updated_at = ? WHERE kakao_id = ?'
        ).bind(status, new Date().toISOString(), String(kakao_id)).run();
        return json({ ok: true });
      }

      // 7) 승인된 회원 전용: 단어장 GitHub 자동 저장 (Worker가 토큰으로 대리 커밋)
      if (url.pathname === '/api/voca/save' && request.method === 'POST') {
        const user = await getAuthUser();
        if (!user) return json({ error: '로그인이 필요합니다.' }, 401);
        if (user.status !== 'approved') return json({ error: '관리자 승인 후 저장할 수 있습니다.' }, 403);

        const { filename, content } = await request.json();
        if (!filename || !content || !/^[A-Za-z0-9._-]+\.txt$/.test(filename)) {
          return json({ error: '유효하지 않은 파일명 또는 내용입니다.' }, 400);
        }

        const owner = env.GITHUB_OWNER || 'ybcho';
        const repo = env.GITHUB_REPO || 'englibook';
        const branch = env.GITHUB_BRANCH || 'main';
        const ghHeaders = {
          Authorization: `Bearer ${env.GITHUB_TOKEN}`,
          Accept: 'application/vnd.github+json',
          'Content-Type': 'application/json',
          'User-Agent': 'englibook-worker',
        };

        const putToGitHub = async (path, text, message) => {
          const apiBase = `https://api.github.com/repos/${owner}/${repo}/contents/${path}`;
          let sha;
          const check = await fetch(`${apiBase}?ref=${branch}`, { headers: ghHeaders });
          if (check.ok) sha = (await check.json()).sha;
          const bytes = new TextEncoder().encode(text);
          let bin = '';
          for (let i = 0; i < bytes.length; i++) bin += String.fromCharCode(bytes[i]);
          const body = { message, content: btoa(bin), branch, ...(sha ? { sha } : {}) };
          return fetch(apiBase, { method: 'PUT', headers: ghHeaders, body: JSON.stringify(body) });
        };

        const saveRes = await putToGitHub(`voca/${filename}`, content, `Add vocab ${filename} by ${user.kakao_id}`);
        if (!saveRes.ok) {
          return json({ error: `GitHub 저장 실패 (${saveRes.status})` }, 502);
        }

        // index.json 갱신
        const listRes = await fetch(`https://api.github.com/repos/${owner}/${repo}/contents/voca?ref=${branch}`, { headers: ghHeaders });
        if (listRes.ok) {
          const items = await listRes.json();
          const files = items.filter(it => it.name.endsWith('.txt')).map(it => it.name).sort();
          const manifest = JSON.stringify({ updatedAt: new Date().toISOString(), files }, null, 2);
          await putToGitHub('voca/index.json', manifest, `Update voca/index.json`);
        }

        return json({ ok: true, filename });
      }

      return json({ error: 'Not Found' }, 404);
    } catch (err) {
      return json({ error: err.message || '서버 오류' }, 500);
    }
  }
};
