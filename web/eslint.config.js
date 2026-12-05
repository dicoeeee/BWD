import parser from "@typescript-eslint/parser";
import boundaries from "eslint-plugin-boundaries";

const projectRoot = import.meta.dirname;
const types = ["app", "feature", "component", "api", "lib"];

export default [
  { ignores: ["dist/**", "node_modules/**"] },
  {
    files: ["src/**/*.{js,jsx,ts,tsx}"],
    languageOptions: { parser, parserOptions: { ecmaFeatures: { jsx: true } } },
    plugins: { boundaries },
    settings: {
      "boundaries/root-path": projectRoot,
      "boundaries/dependency-nodes": ["import", "export", "dynamic-import", "require"],
      "boundaries/additional-dependency-nodes": [
        { selector: "TSImportType > Literal.source", kind: "type" },
        { selector: "TSExternalModuleReference > Literal.expression", kind: "type" },
      ],
      "boundaries/elements": [
        { type: "app", pattern: "src/app" },
        { type: "feature", pattern: "src/features/*" },
        { type: "component", pattern: "src/components" },
        { type: "api", pattern: "src/api" },
        { type: "lib", pattern: "src/lib" },
      ],
      "import/resolver": { typescript: { project: `${projectRoot}/tsconfig.json` } },
    },
    rules: {
      "boundaries/no-unknown": "error",
      "boundaries/no-unknown-files": "error",
      // Each features/<name> folder is one element. Within-element imports are allowed.
      "boundaries/element-types": ["error", {
        default: "disallow",
        rules: [
          { from: ["app"], allow: types },
          { from: ["feature"], allow: ["component", "api", "lib"] },
          { from: ["component"], allow: ["api", "lib"] },
          { from: ["api", "lib"], allow: ["api", "lib"] },
        ],
      }],
    },
  },
  {
    files: ["src/**/*.{js,jsx,ts,tsx}"],
    ignores: ["src/components/graph/KnowledgeGraph.tsx"],
    rules: { "no-restricted-imports": ["error", { patterns: ["@antv/g6", "@antv/g6/*"] }] },
  },
];
