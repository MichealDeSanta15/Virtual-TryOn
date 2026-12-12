import React from 'react';
import ReactDOM from 'react-dom/client';
import { App } from './App';
import { api, auth } from './lib/api';
import './index.css';

const root = document.getElementById('root');
if (!root) throw new Error('Root element is missing from index.html');

/**
 * Google sign-in comes back as a redirect, so the finished session arrives as a
 * one-time code in the URL. Exchange it before the app renders, then strip it
 * from the address bar so it cannot be copied, bookmarked or sent as a referer.
 */
async function exchangeHandoff(): Promise<string | null> {
  const params = new URLSearchParams(window.location.search);
  const code = params.get('oauth');
  const failure = params.get('oauth_error');
  if (!code && !failure) return null;

  params.delete('oauth');
  params.delete('oauth_error');
  const rest = params.toString();
  window.history.replaceState({}, '',
    window.location.pathname + (rest ? `?${rest}` : '') + window.location.hash);

  if (!code) {
    return ({
      denied: 'Google sign-in was cancelled.',
      state: 'That sign-in link did not match this browser. Try again.',
      google: 'Google could not confirm the account. Try again.',
      account: 'That account cannot sign in here. Ask the operator for access.',
    } as Record<string, string>)[failure ?? ''] ?? 'Sign-in failed. Try again.';
  }

  try {
    const session = await api.oauthExchange(code);
    auth.set(session.token);
    return null;
  } catch (error) {
    return error instanceof Error ? error.message : 'Sign-in failed. Try again.';
  }
}

exchangeHandoff().then(problem => {
  ReactDOM.createRoot(root!).render(
    <React.StrictMode>
      <App signInProblem={problem} />
    </React.StrictMode>,
  );
});