/** Standards-compliant OAuth 2.0 PKCE (S256) redirect builder for Clerk/Auth0/Okta. */

function base64Url(bytes) {
  let binary = '';
  bytes.forEach((b) => {
    binary += String.fromCharCode(b);
  });
  return btoa(binary).replace(/\+/g, '-').replace(/\//g, '_').replace(/=+$/, '');
}

export async function startPkceLogin({ authUrl, clientId, redirectUri, scope = 'openid profile email' }) {
  let parsed;
  try {
    parsed = new URL(authUrl);
  } catch {
    throw new Error('Invalid OIDC authorization URL.');
  }
  const isLocalHttp = parsed.protocol === 'http:' && (parsed.hostname === 'localhost' || parsed.hostname === '127.0.0.1');
  if (parsed.protocol !== 'https:' && !isLocalHttp) {
    throw new Error('OIDC authorization URL must use https://.');
  }

  const verifierBytes = new Uint8Array(32);
  crypto.getRandomValues(verifierBytes);
  const verifier = base64Url(verifierBytes);

  const stateBytes = new Uint8Array(16);
  crypto.getRandomValues(stateBytes);
  const state = base64Url(stateBytes);

  const digest = await crypto.subtle.digest('SHA-256', new TextEncoder().encode(verifier));
  const challenge = base64Url(new Uint8Array(digest));

  sessionStorage.setItem('rfp_pkce_verifier', verifier);
  sessionStorage.setItem('rfp_pkce_state', state);

  const params = new URLSearchParams({
    response_type: 'code',
    client_id: clientId,
    redirect_uri: redirectUri || `${window.location.origin}/`,
    scope,
    state,
    code_challenge: challenge,
    code_challenge_method: 'S256',
  });
  window.location.assign(`${authUrl}?${params.toString()}`);
}
