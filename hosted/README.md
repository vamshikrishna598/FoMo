# FoMo on Render

The public demo runs the FoMo pricing engines with editable contract terms. It uses the same synthetic volatility sample as the [SVI guide](../docs/volatility/README.md) and ten portfolio examples from the P&L desk. Pricing changes do not modify the volatility or portfolio examples.

## Deploy

1. In the [Render dashboard](https://dashboard.render.com/), choose **New → Blueprint** and connect the FoMo repository.
2. Choose **deploy/render** for the Blueprint branch. Leave the path at `render.yaml`.
3. Confirm a single **Free** Python web service and no database or disk. Select **Deploy Blueprint**.
4. Once the service is live, open the assigned URL and check `/healthz`. It should return `{"ready":true}`.
5. Open Equity derivatives. The default 90-day European call is worth about $5.4313 per share. In Volatility, check the held-out RMSE of 0.1221 vol points. In P&L, case 3 should show a $149.17 loss.

If you see a missing Blueprint file, check the selected branch. If startup fails, inspect the first error in the Render build or runtime logs. Free services can take time to wake up.

## Local verification

From the repository root with Python 3.12 in a virtual environment, run

```sh
python -m pip install ".[ui,dev,validation]"
python -m pytest tests src/fomo_ui
python -m ruff check .
python -m hosted.prepare
python -m uvicorn hosted.app:app --port 8000
```

Open http://127.0.0.1:8000. Regenerate the assets after editing the interface.

## Public boundaries

The build generates the SVI and P&L examples once. The public server only serves those assets, health checks and bounded price calculations. It accepts no uploaded positions. Use synthetic values only. The price query includes its parameters in the request URL.

The service uses one worker, one active calculation and 20,000 paths per simulation with a fixed seed. Overlapping calculations can return HTTP 429. Public inputs are limited to the ranges on the form. The default pricing volatility is independent of the fitted demonstration surface.

For live market integration, model comparisons beyond the vanilla tree check or private CSV workflows, use [the local desk](../README.md#run-locally). Keep the local server on the loopback interface.

For the optional browser smoke test, install Playwright in your development environment with `python -m pip install playwright` and `python -m playwright install chromium`. With the demo running, use `python -m hosted.smoke`. You can also pass the deployed site URL as the first argument.
