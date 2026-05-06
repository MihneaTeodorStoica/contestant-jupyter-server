/** @type {import('jest').Config} */
module.exports = {
  preset: 'ts-jest',
  testEnvironment: 'node',
  rootDir: '.',
  testMatch: ['<rootDir>/tests/**/*.test.ts'],
  testTimeout: 5 * 60 * 1000, // 5 min — kernel startup + model training can be slow
  verbose: true,
  silent: false,
  // Loads .env into process.env before any test code runs.
  setupFiles: ['<rootDir>/jest.setup.ts'],
  // Run tests serially: each journey mutates shared judge backend state
  // (creates a task, uploads files), so concurrent runs would collide.
  maxWorkers: 1,
};
