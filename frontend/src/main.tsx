import { QueryClientProvider } from '@tanstack/react-query';
import { StrictMode } from 'react';
import { createRoot } from 'react-dom/client';
import { createBrowserRouter, RouterProvider } from 'react-router';

import { queryClient } from './api/queries';
import { Layout } from './components/Layout';
import { AppPage, AppsPage, OutputPage, OutputsPage } from './pages/Apps';
import { ChannelPage } from './pages/Channel';
import { ChannelsPage } from './pages/Channels';
import { ChatPage } from './pages/Chat';
import { ConfigPage } from './pages/Config';
import { CuratePage } from './pages/Curate';
import { HelpPage } from './pages/Help';
import { HistoryPage } from './pages/History';
import { HomePage } from './pages/Home';
import { InboxPage } from './pages/Inbox';
import { PlaylistBrowserPage } from './pages/PlaylistBrowser';
import { PlaylistsPage } from './pages/Playlists';
import { ProfilePage } from './pages/Profile';
import { NotFoundPage, RunsPage, SettingsPage } from './pages/Settings';
import { UsageCallPage, UsagePage } from './pages/Usage';
import { VideoPage } from './pages/Video';
import './styles/global.css';

const router = createBrowserRouter([
  {
    Component: Layout,
    children: [
      { index: true, Component: HomePage },
      { path: 'feed', Component: InboxPage },
      { path: 'video/:id', Component: VideoPage },
      { path: 'channels', Component: ChannelsPage },
      { path: 'channel/:id', Component: ChannelPage },
      { path: 'playlists', Component: PlaylistsPage },
      { path: 'playlists/browse', Component: PlaylistBrowserPage },
      { path: 'history', Component: HistoryPage },
      { path: 'apps', Component: AppsPage },
      { path: 'apps/:name', Component: AppPage },
      { path: 'curate', Component: CuratePage },
      { path: 'outputs', Component: OutputsPage },
      { path: 'outputs/:id', Component: OutputPage },
      { path: 'chat', Component: ChatPage },
      { path: 'chat/:id', Component: ChatPage },
      { path: 'help', Component: HelpPage },
      { path: 'settings', Component: SettingsPage },
      { path: 'settings/profile', Component: ProfilePage },
      { path: 'settings/config', Component: ConfigPage },
      { path: 'settings/runs', Component: RunsPage },
      { path: 'settings/usage', Component: UsagePage },
      { path: 'settings/usage/:id', Component: UsageCallPage },
      { path: '*', Component: NotFoundPage },
    ],
  },
]);

createRoot(document.getElementById('root')!).render(
  <StrictMode>
    <QueryClientProvider client={queryClient}>
      <RouterProvider router={router} />
    </QueryClientProvider>
  </StrictMode>,
);
