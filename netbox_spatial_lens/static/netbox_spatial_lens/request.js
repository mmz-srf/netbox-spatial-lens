/*
 * Writing through NetBox's REST API from a page, shared by the floor layout editor and the Port
 * layout editor: the CSRF token and the JSON round trip. Loaded before the scripts that use it.
 */
(function () {
  'use strict';

  /* NetBox sets CSRF_COOKIE_HTTPONLY, so document.cookie cannot see the token and the write
     comes back 403 "CSRF Failed". The hidden input Django renders is the readable copy. */
  function csrfToken() {
    const input = document.querySelector('input[name="csrfmiddlewaretoken"]');
    return input ? input.value : '';
  }

  /* One request, answered with its JSON. A refusal throws an Error carrying the status and the
     API's own explanation, so an editor can tell the reader which rule a save broke. */
  async function request(method, url, body) {
    const response = await fetch(url, {
      method: method,
      headers: {
        'Content-Type': 'application/json',
        'X-CSRFToken': csrfToken(),
      },
      credentials: 'same-origin',
      body: body ? JSON.stringify(body) : undefined,
    });
    if (!response.ok) {
      const error = new Error(`${method} ${url} returned ${response.status}`);
      error.status = response.status;
      error.detail = await response.json().catch(() => null);
      throw error;
    }
    return response.status === 204 ? null : response.json();
  }

  window.lensRequest = request;
})();
