/**
 * Pages Function — GET /api/img?u=http://…  (2026-12-30 사용자 '사진 없는 회사 아직 많네')
 * 보안 주소(https)가 없는 회사 홈페이지의 사진만 중계 — 우리 사이트가 https라 브라우저가 http 사진을 막음.
 * 사이트가 실제로 쓰는 주소 목록(data/imgs.json)에 있는 것만 허용(아무 주소나 중계하지 않음). 저장하지 않고 하루만 캐시.
 */
export async function onRequestGet({ request, env }) {
  const no = (s, m) => new Response(m, { status: s });
  try {
    const u = new URL(request.url).searchParams.get("u") || "";
    if (!/^http:\/\//.test(u)) return no(400, "bad url");
    const l = await env.ASSETS.fetch(new URL("/data/imgs.json", request.url));
    if (!l.ok || !(await l.json()).includes(u)) return no(403, "not listed");
    const r = await fetch(u, { headers: { "user-agent": "Mozilla/5.0 (compatible; kosdaq-db/1.0; +https://kosdaq-db.pages.dev/)" }, redirect: "manual", cf: { cacheTtl: 86400 } });
    const t = r.headers.get("content-type") || "", n = +(r.headers.get("content-length") || 0);
    if (!r.ok || !/^image\/(jpeg|png|webp|gif|bmp|jpg|pjpeg)/i.test(t) || n > 8e6) return no(404, "no image");
    return new Response(r.body, { headers: { "content-type": t, "cache-control": "public, max-age=86400", "x-content-type-options": "nosniff" } });
  } catch (e) {
    return no(502, "error");
  }
}
