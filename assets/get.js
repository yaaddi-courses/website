/* yaaddi.com/get/ : send a phone to its own store. Computers stay and see both buttons. */
(function () {
  'use strict';
  var ua = (navigator && navigator.userAgent) || '';
  // iPadOS reports itself as a Mac; only a real Mac has no touch screen.
  if (/iPhone|iPad|iPod/.test(ua) || (/Macintosh/.test(ua) && navigator.maxTouchPoints > 1)) {
    location.replace('https://apps.apple.com/app/id6839473485');
  } else if (/Android/.test(ua)) {
    location.replace('https://play.google.com/store/apps/details?id=com.yaaddi.app');
  }
})();
