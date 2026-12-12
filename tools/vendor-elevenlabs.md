# SDK da ElevenLabs (conversa ao vivo)

`static/vendor/elevenlabs/client.js` é o `@elevenlabs/client` empacotado (IIFE, expõe `window.ElevenConversation`).
Os dois worklets de áudio ficam ao lado e precisam ser da MESMA versão do client.

Para atualizar:

    mkdir /tmp/elb && cd /tmp/elb && npm init -y && npm i @elevenlabs/client esbuild
    echo 'import { Conversation } from "@elevenlabs/client"; window.ElevenConversation = Conversation;' > entry.js
    npx esbuild entry.js --bundle --minify --format=iife --target=es2020 --outfile=client.js
    cp node_modules/@elevenlabs/client/worklets/{rawAudioProcessor,audioConcatProcessor}.js .

Copie os três arquivos para `static/vendor/elevenlabs/`.
