// Use the same routed provider as the CLI; never read the user's model credentials.
import { route } from "../dist/data/router.js";
import { dataProviders } from "../dist/engine/factory.js";

const symbol = process.argv[2];
if (!/^[A-Z0-9&.-]+$/.test(symbol)) throw new Error("Invalid symbol");
const { capabilities } = route(dataProviders({}));
const result = await capabilities.profiles.analyst(`XNSE:${symbol}`, {});
console.log(JSON.stringify({ source: result.source, ...result.data }));
