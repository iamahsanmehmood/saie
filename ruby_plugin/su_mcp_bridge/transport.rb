require 'socket'
require 'digest/sha1'
require 'base64'

module SUMCPBridge
  class WSTransport
    WS_MAGIC_STRING = "258EAFA5-E914-47DA-95CA-C5AB0DC85B11"
    WS_OPCODE_CONT  = 0x0
    WS_OPCODE_TEXT  = 0x1
    WS_OPCODE_BIN   = 0x2
    WS_OPCODE_CLOSE = 0x8
    WS_OPCODE_PING  = 0x9
    WS_OPCODE_PONG  = 0xA

    def initialize(start_port = 9876, write_port_file: true)
      @port = start_port
      begin
        @server = TCPServer.new('127.0.0.1', @port)
      rescue StandardError => e
        puts "SUMCPBridge: port #{@port} failed (#{e.message}), trying next..."
        @port += 1
        retry if @port < start_port + 10
        raise "Could not find an available port for SUMCPBridge (tried #{start_port}..#{start_port+9})"
      end
      @client = nil
      puts "SUMCPBridge: WebSocket server listening on port #{@port}"

      if write_port_file
        begin
          port_file = File.join(ENV['USERPROFILE'] || ENV['HOME'], '.su_mcp_port')
          File.write(port_file, @port.to_s)
        rescue => e
          puts "SUMCPBridge: Could not write port file: #{e.message}"
        end
      end
    end

    attr_reader :port

    def close
      if @client
        @client.close rescue nil
        @client = nil
      end
      if @server
        @server.close rescue nil
        @server = nil
      end
    end

    # Non-blocking poll for new connections or messages
    def poll(&block)
      # Accept new client if none
      if @client.nil? && @server
        begin
          socket = @server.accept_nonblock
          if handshake(socket)
            @client = socket
            puts "SUMCPBridge: Client connected via WebSocket"
          else
            socket.close
          end
        rescue IO::WaitReadable, Errno::EINTR
          # No new connection
        rescue => e
          puts "SUMCPBridge: Error accepting connection: #{e.message}"
        end
      end

      # Read from client if exists (drain control frames such as ping/pong immediately)
      if @client
        begin
          16.times do
            break unless @client
            rs, _, _ = IO.select([@client], nil, nil, 0)
            break unless rs && rs.any?

            kind, msg = read_frame(@client)
            if kind == :message
              block.call(msg, self) if block_given?
              break
            elsif kind == :control
              next
            else
              # Client closed or disconnected
              @client.close rescue nil
              @client = nil
              puts "SUMCPBridge: Client disconnected"
              break
            end
          end
        rescue IO::WaitReadable
          # Normal
        rescue => e
          puts "SUMCPBridge: Client error: #{e.message}"
          @client.close rescue nil if @client
          @client = nil
        end
      end
    end

    def send_message(msg)
      return unless @client
      begin
        frame = create_frame(msg, opcode: WS_OPCODE_TEXT)
        @client.write(frame)
      rescue => e
        puts "SUMCPBridge: Send error: #{e.message}"
        @client.close rescue nil
        @client = nil
      end
    end

    private

    def send_pong(payload = "".b)
      return unless @client
      @client.write(create_frame(payload, opcode: WS_OPCODE_PONG))
    rescue => e
      puts "SUMCPBridge: Pong send error: #{e.message}"
    end

    def send_close
      return unless @client
      @client.write(create_frame("".b, opcode: WS_OPCODE_CLOSE))
    rescue StandardError
      nil
    end

    def read_exact(socket, length)
      return "".b if length == 0
      buf = "".b
      while buf.bytesize < length
        chunk = socket.read(length - buf.bytesize)
        return nil unless chunk && !chunk.empty?
        buf << chunk
      end
      buf
    end

    def handshake(socket)
      headers = {}
      while (line = socket.gets)
        line = line.strip
        break if line.empty?
        if line.match(/^([^:]+):\s*(.+)$/)
          headers[$1] = $2
        end
      end

      return false unless headers['Sec-WebSocket-Key']

      accept_key = Base64.strict_encode64(Digest::SHA1.digest(headers['Sec-WebSocket-Key'] + WS_MAGIC_STRING))

      response = "HTTP/1.1 101 Switching Protocols\r\n" +
                 "Upgrade: websocket\r\n" +
                 "Connection: Upgrade\r\n" +
                 "Sec-WebSocket-Accept: #{accept_key}\r\n\r\n"

      socket.write(response)
      true
    end

    def read_frame(socket)
      first_raw = read_exact(socket, 1)
      return [:closed, nil] unless first_raw

      first_byte = first_raw.unpack1("C")
      opcode = first_byte & 0b00001111

      second_raw = read_exact(socket, 1)
      return [:closed, nil] unless second_raw
      second_byte = second_raw.unpack1("C")
      masked = (second_byte & 0b10000000) != 0
      payload_len = second_byte & 0b01111111

      if payload_len == 126
        ext = read_exact(socket, 2)
        return [:closed, nil] unless ext
        payload_len = ext.unpack1("n")
      elsif payload_len == 127
        ext = read_exact(socket, 8)
        return [:closed, nil] unless ext
        payload_len = ext.unpack1("Q>")
      end

      masking_key = nil
      if masked
        mask_raw = read_exact(socket, 4)
        return [:closed, nil] unless mask_raw
        masking_key = mask_raw.bytes
      end

      payload_data = read_exact(socket, payload_len)
      return [:closed, nil] unless payload_data

      if masked && payload_len > 0
        payload_data = payload_data.bytes.each_with_index.map do |byte, i|
          byte ^ masking_key[i % 4]
        end.pack("C*")
      end

      case opcode
      when WS_OPCODE_CLOSE
        send_close
        [:closed, nil]
      when WS_OPCODE_PING
        # RFC 6455: reply immediately with a Pong echoing the exact ping payload
        send_pong(payload_data)
        [:control, nil]
      when WS_OPCODE_PONG
        # Ignore unsolicited or solicited Pong frames
        [:control, nil]
      when WS_OPCODE_TEXT, WS_OPCODE_BIN, WS_OPCODE_CONT
        [:message, payload_data.force_encoding("UTF-8")]
      else
        [:control, nil]
      end
    end

    def create_frame(msg, opcode: WS_OPCODE_TEXT)
      payload = msg.b
      length = payload.bytesize

      frame = "".b
      frame << (0b10000000 | (opcode & 0b00001111)).chr # FIN + opcode

      if length <= 125
        frame << length.chr
      elsif length <= 65535
        frame << 126.chr
        frame << [length].pack("n")
      else
        frame << 127.chr
        frame << [length].pack("Q>")
      end

      frame << payload
      frame
    end
  end
end
