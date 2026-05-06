export interface Config {
  judgeBaseUrl: string;
  jupyterBaseUrl: string;
  proxyBaseUrl: string;
  organizationSlug: string;
  competitionSlug: string;
  username: string;
  password: string;
}

const required = (key: string): string => {
  const v = process.env[key];
  if (v === undefined || v === '') {
    throw new Error(
      `Missing required env var ${key}. Copy .env.example to .env and fill it in.`,
    );
  }
  return v;
};

export const loadConfig = (): Config => ({
  judgeBaseUrl:    required('JUDGE_BASE_URL'),
  jupyterBaseUrl:  required('JUPYTER_BASE_URL'),
  proxyBaseUrl:    required('PROXY_BASE_URL'),
  organizationSlug: required('TEST_ORG_SLUG'),
  competitionSlug:  required('TEST_COMPETITION_SLUG'),
  username:        required('TEST_USERNAME'),
  password:        required('TEST_PASSWORD'),
});
