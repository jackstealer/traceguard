import base from './playwright.config'
// Regenerates the README screenshots: npx playwright test -c playwright.shots.config.ts
export default { ...base, testDir: './shots', use: { ...base.use, viewport: { width: 1440, height: 900 }, colorScheme: 'dark' } }
