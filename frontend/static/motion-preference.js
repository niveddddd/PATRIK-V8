/* Match the dashboard preference before rendering the sign-in page. */
try {document.documentElement.dataset.motion=localStorage.getItem('patrik_studio_motion')==='false'?'off':'on';}catch{}
