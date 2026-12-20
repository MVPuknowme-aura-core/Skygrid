// Workers Builds can override the name from Wrangler's config. Never publish
// this proxy over a different Worker connected to the same Git repository.
const { WRANGLER_CI_OVERRIDE_NAME: target, WORKERS_CI: builds } = process.env;
if ((target !== undefined || builds === '1') && target !== 'skygrid') {
  console.error('This repository builds only the skygrid Worker. Check the Workers Builds Git connection.');
  process.exitCode = 1;
}
