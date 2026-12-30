// Browsers slow down the timers of a page that is out of sight, but not the ones in here.
setInterval(() => postMessage(null), 1000);
