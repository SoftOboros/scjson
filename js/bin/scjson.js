#!/usr/bin/env node
/**
 * Agent Name: js-cli-runner
 *
 * Part of the scjson project.
 * Developed by Softoboros Technology Inc.
 * Licensed under the BSD 1-Clause License.
 */

const { program, runCli } = require('../dist/index.js');
runCli(program, process.argv);
