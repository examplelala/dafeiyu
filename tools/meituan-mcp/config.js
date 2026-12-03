'use strict';

const { version: VERSION } = require('./package.json');
const CHROME = process.env.MEITUAN_CHROME || 'C:/Program Files/Google/Chrome/Application/chrome.exe';
const PORT = Number(process.env.MEITUAN_MCP_PORT || 18080);

const PROFILES = {
  mt: {
    dir: process.env.MEITUAN_MT_PROFILE || 'F:/temp/pw-login',
    opts: {
      headless: false,
      executablePath: CHROME,
      args: ['--disable-blink-features=AutomationControlled', '--window-size=430,900'],
      locale: 'zh-CN',
      viewport: { width: 390, height: 844 },
      deviceScaleFactor: 2,
      isMobile: true,
      hasTouch: true,
      permissions: ['geolocation'],
      timezoneId: 'Asia/Shanghai',
    },
  },
  dp: {
    dir: process.env.MEITUAN_DP_PROFILE || 'F:/temp/pw-dp-pc',
    opts: {
      headless: process.env.DIANPING_HEADLESS !== 'false',
      executablePath: CHROME,
      args: ['--disable-blink-features=AutomationControlled', '--window-size=1280,900'],
      locale: 'zh-CN',
      viewport: { width: 1280, height: 860 },
      timezoneId: 'Asia/Shanghai',
    },
  },
};

module.exports = { VERSION, PORT, PROFILES };
