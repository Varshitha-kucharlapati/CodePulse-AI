# CodePulse AI portfolio site

This static showcase displays CodePulse screenshots and measured evaluation results. It has no backend or sign-in. The build assembles a six-file deployment folder from explicitly named files.

## Build and preview

From the repository root, run `node portfolio/build.mjs`. To preview it with Python, run `python -m http.server 15673 --bind 127.0.0.1 --directory portfolio/dist` and open [the local preview](http://127.0.0.1:15673).

## Publish on the free Firebase plan

Use a dedicated Firebase project on the Spark plan. Sign in through the official browser prompt and use a project you control. If the project lacks a default Hosting site, create one with `firebase hosting:sites:create SITE_ID --project PROJECT_ID`. Firebase prints the live URL when deployment succeeds. [Firebase Hosting setup](https://firebase.google.com/docs/hosting/quickstart) · [Default Hosting site](https://firebase.google.com/docs/hosting/default-site)

```powershell
npx.cmd --yes firebase-tools@15.37.0 login
node portfolio/build.mjs
npx.cmd --yes firebase-tools@15.37.0 deploy --only hosting --project PROJECT_ID --config portfolio/firebase.json
```

After verifying the public URL, add its URL prefix in Google Search Console, verify ownership and request indexing with URL Inspection. Google determines when and whether the page appears in search. [Google Search indexing](https://developers.google.com/search/docs/crawling-indexing/ask-google-to-recrawl)
