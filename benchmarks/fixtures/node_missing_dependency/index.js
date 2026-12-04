const _ = require("lodash");
module.exports = (s) => _.kebabCase(s);
if (require.main === module) console.log(module.exports("Hello World"));
