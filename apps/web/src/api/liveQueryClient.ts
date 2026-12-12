import { QueryClient } from '@tanstack/react-query';

export function createLiveQueryClient() {
  return new QueryClient({
    defaultOptions: {
      queries: {
        // The API is on loopback, so losing Wi-Fi must not freeze polling on old data.
        networkMode: 'always',
        retry: false,
        refetchOnWindowFocus: false,
      },
      mutations: {
        networkMode: 'always',
        retry: false,
      },
    },
  });
}
