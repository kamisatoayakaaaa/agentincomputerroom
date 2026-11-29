public class Client {
    public static void main(String[] args) {
        BankAccount account = new BankAccount(100);
        account.deposit(25);
        assert account.getBalance() == 125 : "deposit 必须更新余额";
        boolean rejected = false;
        try {
            account.deposit(0);
        } catch (IllegalArgumentException expected) {
            rejected = true;
        }
        assert rejected : "必须拒绝非正数金额";
        System.out.println("银行测试通过");
    }
}
